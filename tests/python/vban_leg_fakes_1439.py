"""Fakes for tests/python/test_vban_leg_1439.py (not collected: no `test_` prefix).

One JSON state file (env FAKE_STATE) is shared by fake `nmcli`, `ip`, `nft`, `systemctl` and `sysctl`
on PATH, so what the lib does through one tool is what it reads back through another:
  * nmcli keeps the NetworkManager profiles and the profile APPLIED to each device (a `modify` changes
    only the saved profile; `device reapply` / `connection up` copy it onto the device, like NM);
  * ip derives the device's addresses, routes and rules from the APPLIED profile only;
  * nft keeps the loaded table: `-f FILE` (or a restart of the filter unit) loads it, `list table`
    prints it in the nft 1.0.9 listing shape (the netns render, pinned) with the scripted counters;
  * sysctl `-p FILE` writes the keys into the fake /proc/sys tree (env FAKE_PROC_SYS).
Every call is logged as one argv line into state["log"].
"""
import json
import os
import re  # noqa: F401 (nft_render)
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "vban_leg_1439"
NETNS_RENDER = FIXTURES / "nft-list-table-netns.txt"

RENDER_SRC = r'''
def nft_render(text):
    """What `nft list table` prints after `nft -f` of TEXT: the table block after the `delete table`
    line, comments gone, 4-space indents as tabs, every counter at 0, a blank line between chains (the
    nft 1.0.9 shape, pinned against a real render by the pytest)."""
    out = []
    body = text.split("\n")
    body = body[next(i for i, l in enumerate(body) if l.startswith("delete table")) + 1:]
    for l in body:
        if not l.strip() or l.strip().startswith("#"):
            continue
        n = (len(l) - len(l.lstrip(" "))) // 4
        l = "\t" * n + l.strip()
        l = re.sub(r"\bcounter\b", "counter packets 0 bytes 0", l)
        if l.strip().startswith("chain ") and out and out[-1].strip() == "}":
            out.append("")
        out.append(l)
    return "\n".join(out) + "\n"
'''
exec(RENDER_SRC)  # defines nft_render here too: the pytest pins it to real nft renders

NMCLI = r'''
import json, os, sys, uuid as _uuid
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["nmcli"] + a)
def save(): json.dump(s, open(p, "w"))
def prof(ref):
    for x in s["profiles"]:
        if x["uuid"] == ref or x["props"].get("connection.id") == ref:
            return x
    return None
def out(t):
    sys.stdout.write(t)
def link(d, up):
    # issue 1495: NetworkManager brings a device's link UP when it activates a profile on it
    f = os.path.join(s.get("sysfs", ""), "class", "net", d, "flags")
    if s.get("sysfs") and os.path.isdir(os.path.dirname(f)):
        open(f, "w").write("0x1003\n" if up else "0x1002\n")
def deactivate(d):
    gone = s["applied"].pop(d, None) or {}
    s["active"].pop(d, None)
    # issue 1495: model a rule two active profiles share being removed with the one that goes (any deactivation:
    # a delete or a `device disconnect`)
    if s.get("delete_drops_shared_rules") and gone.get("ipv4.routing-rules"):
        for dd, pr in s["applied"].items():
            if pr.get("ipv4.routing-rules") == gone["ipv4.routing-rules"]:
                pr["ipv4.routing-rules"] = ""
# issue 1553: the audio VLAN's DHCP server. A device listed in state "dhcp" gets that lease ("" = the server
# does not answer); a Dante leg (route-table 70) not listed gets 10.77.7.115/24 (the owner's strih-snv lease, 30.11.2026).
def lease(d, pr):
    if d in s["dhcp"]: return s["dhcp"][d]
    return "10.77.7.115/24" if pr.get("ipv4.route-table") == "70" else ""
def addrs_of(pr, d):
    if pr.get("ipv4.method") == "auto": return [lease(d, pr).split("/")[0]] if lease(d, pr) else []
    if pr.get("ipv4.method") == "manual": return [v.split("/")[0] for v in pr.get("ipv4.addresses", "").split(",") if v]
    return []
if a[:1] == ["--wait"]:
    a = a[2:]
if a[:1] == ["-g"]:
    fields = a[1]; rest = a[2:]
    if rest[:2] == ["connection", "show"] and len(rest) == 2:
        if s.get("list_fails"):
            sys.stderr.write("Error: Could not create NMClient object\n"); save(); sys.exit(8)
        for x in s["profiles"]:
            dev = next((d for d, u in s["active"].items() if u == x["uuid"]), "")
            vals = {"UUID": x["uuid"], "TYPE": x["type"], "DEVICE": dev, "NAME": x["props"].get("connection.id", "")}
            out(":".join(vals[f] for f in fields.split(",")) + "\n")
    elif rest == ["connection", "show", "--active"]:
        if s.get("active_list_fails"):
            sys.stderr.write("Error: Could not create NMClient object\n"); save(); sys.exit(8)
        for d, u in s["active"].items():
            out(":".join({"UUID": u, "DEVICE": d}[f] for f in fields.split(",")) + "\n")
    elif rest[:2] == ["connection", "show"]:
        x = prof(rest[2])
        if x is None:
            sys.stderr.write("Error: no such connection profile\n"); save(); sys.exit(10)
        v = x["uuid"] if fields == "connection.uuid" else x["props"].get(fields, "")
        if fields == "802-3-ethernet.mac-address":
            v = v.upper().replace(":", "\\:")
        out(v + "\n")
    else:
        save(); sys.exit(2)
    save(); sys.exit(0)
cmd = a[:2]
if cmd == ["connection", "modify"]:
    x = prof(a[2]); kv = a[3:]
    for i in range(0, len(kv), 2):
        x["props"][kv[i]] = kv[i + 1]
    # NetworkManager autoconnects an inactive profile the moment it is armed, when its device can come up
    # (a VLAN: its parent has carrier) -- on atlantic that is the unannounced rig-link reset
    d = x["props"].get("connection.interface-name", "")
    can = s["carrier"].get(x["props"].get("vlan.parent", d), True)
    if x["props"].get("connection.autoconnect") == "yes" and x["uuid"] not in s["active"].values() and d and can:
        s["active"][d] = x["uuid"]; s["applied"][d] = dict(x["props"]); s["log"].append(["nm-autoconnect", d])
        link(d, True)
elif cmd == ["connection", "add"]:
    kv = a[2:]; new = {"uuid": str(_uuid.uuid4()), "type": "802-3-ethernet", "props": {
        "ipv4.method": "auto", "connection.autoconnect": "yes", "ipv6.method": "auto"}}
    i = 0
    while i < len(kv):
        k, v = kv[i], kv[i + 1]
        if k == "type": new["type"] = "vlan" if v == "vlan" else "802-3-ethernet"
        elif k == "con-name": new["props"]["connection.id"] = v
        elif k == "ifname": new["props"]["connection.interface-name"] = v
        else: new["props"][k] = v
        i += 2
    s["profiles"].append(new)
elif cmd == ["connection", "delete"]:
    x = prof(a[2]); s["profiles"].remove(x)
    for d in [d for d, u in s["active"].items() if u == x["uuid"]]:
        deactivate(d)
elif cmd == ["device", "reapply"]:
    d = a[2]
    if d not in s["active"] or s.get("reapply_fails"):
        sys.stderr.write("Error: Reapplying connection failed: Can't reapply changes\n"); save(); sys.exit(10)
    new = prof(s["active"][d])["props"]
    if any(new.get(k) != s["applied"][d].get(k) for k in ("connection.interface-name", "vlan.parent", "vlan.id")):
        sys.stderr.write("Error: Reapplying connection failed: Can't reapply changes to the device identity\n")
        save(); sys.exit(10)
    s["applied"][d] = dict(new)
elif cmd == ["connection", "up"]:
    x = prof(a[2]); d = a[a.index("ifname") + 1] if "ifname" in a else x["props"]["connection.interface-name"]
    if d in s.get("unmanaged", {}):
        sys.stderr.write("Error: Connection activation failed: device is strictly unmanaged\n"); save(); sys.exit(4)
    if not s["carrier"].get(d, True):
        sys.stderr.write("Error: Connection activation failed: No suitable device found (no carrier)\n")
        save(); sys.exit(4)
    # issue 1495 (live, stream-snv 9.11.2026): NetworkManager's address conflict detection refuses an
    # address another live interface already holds ("IP address 10.77.7.204 cannot be configured because
    # it is already in use in the network by host 00:E0:4C:68:01:85"), unless the profile turns it off
    # with ipv4.dad-timeout 0.
    want = x["props"].get("ipv4.addresses", "").split("/")[0]
    held = [dd for dd, pr in s["applied"].items() if dd != d and want and want in addrs_of(pr, dd)]
    if held and x["props"].get("ipv4.dad-timeout") != "0":
        sys.stderr.write("Error: Connection activation failed: IP configuration could not be reserved "
                         "(no available address, timeout, etc.)\n")
        s["log"].append(["nm-acd-refused", d, want, held[0]])
        save(); sys.exit(4)
    for dd in [dd for dd, u in s["active"].items() if u == x["uuid"]]:
        del s["active"][dd]
    s["active"][d] = x["uuid"]; s["applied"][d] = dict(x["props"])
    link(d, True)
elif cmd == ["connection", "down"]:
    x = prof(a[2])
    for d in [d for d, u in s["active"].items() if u == x["uuid"]]:
        del s["active"][d]; s["applied"].pop(d, None)
elif cmd == ["device", "disconnect"]:
    # issue 1495: deactivates the device (its address goes) and blocks autoconnect on it
    d = a[2]
    if d not in s["active"]:
        sys.stderr.write("Error: Device '%s' (%s) disconnecting failed: This device is not active\n" % (d, d))
        save(); sys.exit(10)
    deactivate(d); s.setdefault("blocked", {})[d] = True
elif cmd == ["device", "set"]:
    d = a[2]
    if a[3:5] == ["managed", "no"]:
        s.setdefault("unmanaged", {})[d] = True
        s["active"].pop(d, None); s["applied"].pop(d, None)
    elif a[3:5] == ["managed", "yes"]:
        s.setdefault("unmanaged", {}).pop(d, None)
    else:
        save(); sys.exit(2)
elif cmd == ["general", "reload"]:
    pass
else:
    save(); sys.exit(2)
save()
'''

IP = r'''
import json, os, sys
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["ip"] + a); json.dump(s, open(p, "w"))
# issue 1553: the audio VLAN's DHCP server. A device listed in state "dhcp" gets that lease ("" = the server
# does not answer); a Dante leg (route-table 70) not listed gets 10.77.7.115/24 (the owner's strih-snv lease, 30.11.2026).
def lease(d, pr):
    if d in s["dhcp"]: return s["dhcp"][d]
    return "10.77.7.115/24" if pr.get("ipv4.route-table") == "70" else ""
def addrs(d):
    pr = s["applied"].get(d)
    if not pr: return []
    if pr.get("ipv4.method") == "auto": return [lease(d, pr)] if lease(d, pr) else []
    if pr.get("ipv4.method") == "manual":
        return [x.strip() for x in pr.get("ipv4.addresses", "").split(",") if x.strip()]
    return []
out = sys.stdout.write
if a[:3] == ["link", "set", "dev"] and a[4:] in (["up"], ["down"]):
    if s.get("link_set_fails"):
        sys.stderr.write("RTNETLINK answers: Operation not permitted\n"); sys.exit(2)
    f = os.path.join(s["sysfs"], "class", "net", a[3], "flags")
    if not os.path.isdir(os.path.dirname(f)):
        sys.stderr.write('Cannot find device "%s"\n' % a[3]); sys.exit(1)
    open(f, "w").write("0x1003\n" if a[4] == "up" else "0x1002\n")
    sys.exit(0)
if a == ["-o", "-4", "addr", "show"]:
    for d in s["applied"]:
        for x in addrs(d):
            out("5: %s    inet %s scope global %s\\       valid_lft forever preferred_lft forever\n" % (d, x, d))
    sys.exit(0)
if a[:4] == ["-4", "-o", "addr", "show"]:
    d = a[a.index("dev") + 1]
    # issue 1553 review: a DHCP server that answers late -- state "dhcp_after" {dev: N} = the first N address
    # reads of dev find no lease yet (a `connection up` / `device reapply` returns before the DHCP answer)
    if s.get("dhcp_after", {}).get(d, 0) > 0 and s["applied"].get(d, {}).get("ipv4.method") == "auto":
        s["dhcp_after"][d] -= 1
        json.dump(s, open(p, "w"))
        sys.exit(0)
    for x in addrs(d):
        out("5: %s    inet %s scope global noprefixroute %s\\       valid_lft forever preferred_lft forever\n" % (d, x, d))
elif a == ["-4", "route", "show", "default"]:
    rig = s.get("rig_if", "enp56s0")
    # the atlantic reset, one step per route read: "stale" (NetworkManager still holds the route, the driver
    # has not reported the carrier yet), "down" (carrier lost: +1 carrier_changes on the transition),
    # "back" (carrier again: +1); carrier + carrier_changes live in the fake sysfs
    if s.get("reset_plan"):
        step = s["reset_plan"].pop(0)
        net = os.path.join(s["sysfs"], "class", "net", rig)
        cc = int(open(os.path.join(net, "carrier_changes")).read().strip() or 0)
        car = open(os.path.join(net, "carrier")).read().strip()
        if step == "down" and car == "1":
            open(os.path.join(net, "carrier"), "w").write("0\n"); cc += 1
        if step == "back" and car != "1":
            open(os.path.join(net, "carrier"), "w").write("1\n"); cc += 1
        open(os.path.join(net, "carrier_changes"), "w").write("%d\n" % cc)
        json.dump(s, open(p, "w"))
    if open(os.path.join(s["sysfs"], "class", "net", rig, "carrier")).read().strip() == "1" \
            or not os.path.isdir(os.path.join(s["sysfs"], "class", "net", rig)):
        out("default via 10.77.8.1 dev %s proto static metric 100 \n" % rig)
    for d, pr in s["applied"].items():
        if pr.get("ipv4.method") == "auto" and pr.get("ipv4.never-default") != "yes":
            out("default via 10.77.7.1 dev %s proto dhcp src %s metric 101 \n" % (d, s["dhcp"][d].split("/")[0]))
    for d in s.get("extra_default", []):
        out("default via 10.77.7.1 dev %s proto static metric 50 \n" % d)
elif a[:4] == ["-4", "route", "show", "dev"]:
    d = a[4]
    for x in addrs(d):
        ip, plen = x.split("/")
        # issue 1553: ipv4.route-table holds a DHCP lease's connected route out of main, like a static /24's
        if plen != "32" and s["applied"][d].get("ipv4.method") == "auto" \
                and s["applied"][d].get("ipv4.route-table") != "70":
            out("10.77.7.0/%s proto kernel scope link src %s metric 101 \n" % (plen, ip))
elif a == ["-4", "rule", "show"]:
    out("0:\tfrom all lookup local\n")
    for d, pr in s["applied"].items():
        for r in [r.strip() for r in pr.get("ipv4.routing-rules", "").split(",") if r.strip()]:
            t = r.split()
            out("%s:\tfrom %s lookup %s proto static\n" % (t[1], t[3], t[5]))
    out("32766:\tfrom all lookup main\n32767:\tfrom all lookup default\n")
elif a[:5] == ["-4", "route", "show", "table", "70"]:
    for d, pr in s["applied"].items():
        # ipv4.route-table: NetworkManager puts the connected route of an address in that table
        if pr.get("ipv4.route-table") == "70":
            for x in addrs(d):
                ip, plen = x.split("/")
                out("%s.0/%s dev %s proto kernel scope link src %s metric 400 \n" % (ip.rsplit(".", 1)[0], plen, d, ip))
        for r in [r.strip() for r in pr.get("ipv4.routes", "").split(",") if r.strip()]:
            net, tbl = r.split()
            if tbl == "table=70":
                out("%s dev %s proto static scope link metric 101 \n" % (net, d))
else:
    sys.exit(2)
'''

NFT = r'''
import json, os, re, sys

%(render)sp = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
ns = os.environ.get("FAKE_NFT_NS") == "1"   # issue 1519: inside the fake `unshare -n` = a throwaway netns
s["log"].append(["nft"] + (["@netns"] if ns else []) + a)
tk = "nft_ns" if ns else "nft_other"
def save(): json.dump(s, open(p, "w"))
def fixture_blocks():
    """issue 1519: the real nft 1.0.9 netns render of dstack's two pinned files, one block per table."""
    out, cur = {}, None
    for l in open(s["nft_fixture"]).read().split("\n"):
        m = re.match(r"^table inet (\S+) \{$", l)
        if m:
            cur = m.group(1); out[cur] = []
        if cur:
            out[cur].append(l)
            if l == "}":
                cur = None
    return {k: "\n".join(v) + "\n" for k, v in out.items()}
if a[:1] == ["-D"]:
    # issue 1519: `nft -D dante_leg=<iface> -f <file>` -- dstack's generic file, keyed on the leg's name
    if s.get("nft_load_fail") and not ns:
        sys.stderr.write("Error: Could not process rule\n"); save(); sys.exit(1)
    iface = a[1].split("=", 1)[1]
    text = open(a[a.index("-f") + 1]).read()
    m = re.search(r"(?m)^table inet (\S+)$", text)
    pinned = [open(f).read() for f in s.get("nft_fixture_files", [])]
    if text in pinned:
        block = fixture_blocks()[m.group(1)].replace('"zzleg0.70"', '"%s"' % iface)
    else:
        block = nft_render(text).replace("$dante_leg", '"%s"' % iface)
    s.setdefault(tk, {})[m.group(1)] = block
    save(); sys.exit(0)
if a == ["list", "ruleset"] and not ns:
    # issue 1519: the whole ruleset = a scripted extra (another firewall's NAT) + every loaded table
    sys.stdout.write(s.get("nft_ruleset_extra", "") + "".join(s.get("nft_other", {}).values())
                     + (s.get("nft_render") or "")); save(); sys.exit(0)
if a[:3] == ["list", "table", "inet"] and a[3] in s.get(tk, {}):
    sys.stdout.write(s[tk][a[3]]); save(); sys.exit(0)
if ns:
    sys.stderr.write("Error: No such file or directory\n"); save(); sys.exit(1)
if a == ["delete", "table", "inet", "vban_dante70"] and s.get("nft_render") is not None:
    s["nft_render"] = None; save(); sys.exit(0)
if a[:1] == ["-f"]:
    text = open(a[1]).read()
    m = re.search(r"(?m)^table inet (\S+)$", text)
    if m and m.group(1) != "vban_dante70":   # issue 1495: another table (the retiring filter) is kept apart
        s.setdefault("nft_other", {})[m.group(1)] = nft_render(text)
        save(); sys.exit(0)
    s["nft_loaded_file"] = text; s["nft_render"] = nft_render(s["nft_loaded_file"])
    save(); sys.exit(0)
if a[:3] == ["delete", "table", "inet"]:
    if a[3] not in s.get("nft_other", {}):
        sys.stderr.write("Error: No such file or directory\n"); save(); sys.exit(1)
    del s["nft_other"][a[3]]
    save(); sys.exit(0)
if a == ["list", "table", "inet", "vban_dante70"]:
    if s.get("nft_unreadable"):
        sys.stderr.write("Error: Operation not permitted\n"); save(); sys.exit(1)
    r = s.get("nft_render")
    if r is None:
        sys.stderr.write("Error: No such file or directory\n"); save(); sys.exit(1)
    i = s["nft_calls"]; s["nft_calls"] = i + 1
    seq = s["nft_counters"]; acc, off = seq[min(i, len(seq) - 1)]
    lines = r.split("\n")
    lines = [re.sub(r"counter packets \d+ bytes \d+ accept", "counter packets %d bytes %d accept" % (acc, acc * 1490), l)
             if "udp dport" in l and "accept" in l and "saddr" in l else l for l in lines]
    lines = [re.sub(r"counter packets \d+ bytes \d+$", "counter packets %d bytes %d" % (off, off * 1490), l)
             if "!=" in l else l for l in lines]
    sys.stdout.write("\n".join(lines))
    save(); sys.exit(0)
save(); sys.exit(2)
'''

SYSTEMCTL = r'''
import json, os, re, sys

%(render)sp = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["systemctl"] + a)
def save(): json.dump(s, open(p, "w"))
args = [x for x in a if not x.startswith("-")]
verb = args[0] if args else ""
u = s["units"].setdefault(args[1] if len(args) > 1 else "", {"enabled": False, "active": False})
if verb == "is-enabled":
    if "-q" not in a: print("enabled" if u["enabled"] else "disabled")
    save(); sys.exit(0 if u["enabled"] else 1)
if verb == "is-active":
    if "-q" not in a: print("active" if u["active"] else "inactive")
    save(); sys.exit(0 if u["active"] else 3)
if verb == "enable": u["enabled"] = True
elif verb == "disable":
    u["enabled"] = False
    if "--now" in a: u["active"] = False
elif verb == "stop": u["active"] = False
elif verb in ("restart", "start") and args[1] in s.get("unit_files", {}):
    # issue 1519: a unit that runs its ExecStart lines (the dstack leg filter loader) through the fake nft
    import subprocess
    save()
    for line in open(s["unit_files"][args[1]]).read().splitlines():
        if line.startswith("ExecStart="):
            argv = line.split("=", 1)[1].split()
            if subprocess.run(["nft"] + argv[1:]).returncode != 0:
                s = json.load(open(p)); s["units"][args[1]]["active"] = False; save(); sys.exit(1)
    s = json.load(open(p)); s["units"].setdefault(args[1], {"enabled": False, "active": False})["active"] = True
elif verb in ("restart", "start"):
    u["active"] = True
    if s.get("unit_runs_nft"):
        f = s["unit_runs_nft"]
        s["nft_loaded_file"] = open(f).read(); s["nft_render"] = nft_render(s["nft_loaded_file"])
elif verb == "try-restart":
    if not u["active"]:
        save(); sys.exit(0)
    s.setdefault("restarted", []).append(args[1])
elif verb == "show":
    sys.stdout.write(s.get("show", {}).get(args[-1], ""))
elif verb == "daemon-reload": pass
save()
'''

SYSCTL = r'''
import json, os, sys
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["sysctl"] + a); json.dump(s, open(p, "w"))
if "-p" in a:
    root = os.environ["FAKE_PROC_SYS"]
    for line in open(a[a.index("-p") + 1]):
        line = line.strip()
        if not line or line.startswith("#"): continue
        k, v = [x.strip() for x in line.split("=", 1)]
        f = os.path.join(root, k.replace(".", "/") if "/" not in k else k)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w").write(v + "\n")
    sys.exit(0)
sys.exit(2)
'''


ARPING = r'''
import json, os, sys
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["arping"] + a); json.dump(s, open(p, "w"))
if a == ["-V"]:
    print(s.get("arping_version", "arping from iputils 20240117")); sys.exit(0)
sys.exit(s.get("arping_rc", 0))
'''

UNSHARE = r'''
import json, os, sys
# issue 1519: `unshare -n CMD...` -- a fresh, empty network namespace for the fake nft
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["unshare"] + a[:1]); s["nft_ns"] = {}; json.dump(s, open(p, "w"))
assert a[0] == "-n", a
os.environ["FAKE_NFT_NS"] = "1"
os.execvp(a[1], a[1:])
'''

PGREP = r'''
import json, os, sys
p = os.environ["FAKE_STATE"]; s = json.load(open(p)); a = sys.argv[1:]
s["log"].append(["pgrep"] + a); json.dump(s, open(p, "w"))
sys.exit(0 if a[-1] in s.get("procs", []) else 1)
'''


# issue 1495: stream-snv's facts before it moved to ONE NIC + Dante (9.11.2026): the USB-C NIC leg and
# mbc.lan's VBAN `stream`. The tests that pin the `mac:` leg / the stream role's obs-vban source run on a
# copy of the box facts with these lines (the rollback shape the fact file names).
# issue 1553: the lease the fake DHCP server gives a Dante leg (route-table 70) the test's "dhcp" state does not
# name (the IP / NMCLI fakes carry the same literal); the owner's live strih-snv lease, 30.11.2026
DANTE_LEASE = "10.77.7.115/24"
DANTE_LEASE_IP = DANTE_LEASE.split("/")[0]
DANTE_SUBNET = "dhcp:10.77.7.0/24"
DANTE_RULE = "priority 100 from 10.77.7.0/24 table 70"

STREAM_SNV_PRE_1495 = {
    "STRIH_PROGRAM_VBAN_STREAMS": "stream", "STRIH_PROGRAM_VBAN_PORT": "6980", "STRIH_PROGRAM_VBAN_RESERVE_MS": "80",
    "STRIH_PROGRAM_VBAN_LEG": "mac:00:e0:4c:68:01:85", "STRIH_PROGRAM_VBAN_SENDER": "10.77.7.232",
    # issue 1553: the VBAN-only /32 leg keeps the fixed address the console unicasts to (a Dante leg is DHCP)
    "STRIH_PROGRAM_VBAN_LEG_ADDR": "10.77.7.204",
    "STRIH_DANTE_DEVICES": "none",
    # issues 1510 + 1513: no program Dante device = no latency terms and no TX
    "STRIH_DANTE_NETWORK_LATENCY_MS": "none", "STRIH_DANTE_RECEIVE_BUFFER_MS": "none",
    "STRIH_DANTE_TX": "none", "STRIH_DANTE_TX_TRACK": "none",
    "STRIH_DANTE_RESEND_FROM": "none",   # issue 1553: no program device = no resend link
    "STRIH_DANTE_RX_WORK_MARGIN_MS": "none",   # issue 1708: and no margin of its blocks
}
# issue 1502 moved stream-snv's rig NIC to a USB 2.5 GbE adapter renamed rig0; the issue-1439 / 1495 tests
# replay the boxes BEFORE that move, on the onboard r8169 rig NIC enp56s0.
STREAM_SNV_PRE_1502_NIC = {
    "STRIH_NIC_DRIVER": "r8169", "STRIH_NIC_OOT_DRIVER": "none", "STRIH_NIC_MIN_USB_MBPS": "none",
    "STRIH_NIC_MIN_LINK_MBPS": "1000", "STRIH_NIC_RENAME": "none",
}
STREAM_SNV_PRE_1495.update(STREAM_SNV_PRE_1502_NIC)
# issue 1536 (18.11.2026): the PP boxes moved to VLAN 70 legs + Dante (dsg) + the Dante GM; before that they
# were the obs-vban boxes on the flat LAN (lv1's VBAN straight to the rig NIC, no leg). The tests that pin the
# VBAN program / leg-less shape on a PP box run on these lines (the rollback shape the fact files name).
PP_PRE_1536_COMMON = {
    "STRIH_PROGRAM_VBAN_LEG": "none", "STRIH_PROGRAM_VBAN_LEG_ADDR": "none", "STRIH_PROGRAM_VBAN_SENDER": "none",
    "STRIH_DANTE_DEVICES": "none", "STRIH_DANTE_GM": "10.77.8.110",
    "STRIH_DANTE_NETWORK_LATENCY_MS": "none", "STRIH_DANTE_RECEIVE_BUFFER_MS": "none",
    "STRIH_DANTE_RX_WORK_MARGIN_MS": "none",   # issue 1708
    "STRIH_DANTE_RX_STAMP_MARGIN_MS": "none",   # issue 1553: a VBAN rollback sets every Dante term none
    "STRIH_DANTE_RESEND_FROM": "none",   # issue 1553 (18.12.2026): and no resend link (the PP boxes ask dsg now)
}
PP_PRE_1536 = {
    "strih-pp": dict(PP_PRE_1536_COMMON, STRIH_PROGRAM_VBAN_STREAMS="strih-obs", STRIH_PROGRAM_VBAN_PORT="6981",
                     STRIH_PROGRAM_VBAN_RESERVE_MS="40"),
    "stream-pp": dict(PP_PRE_1536_COMMON, STRIH_PROGRAM_VBAN_STREAMS="stream", STRIH_PROGRAM_VBAN_PORT="6980",
                      STRIH_PROGRAM_VBAN_RESERVE_MS="40", STRIH_NIC_RENAME="none"),
}
# issue 1584 (owner 9.12.2026): an SNV PC takes its Dante leg address STATIC in the OS from its renumber window
# on (`static:<addr>/24`, strih-snv since 14.12.2026). The 1439 / 1519 / 1553 tests pin the VLAN leg mechanics
# on strih-snv's layout with the DHCP Dante leg (the form PP and the SNV boxes before their window keep), so
# their copy carries strih-snv's pre-1584 DHCP fact; tests/python/test_dante_leg_static_1584.py edits it to
# `static:` and pins the static form.
STRIH_SNV_PRE_1584 = {"STRIH_PROGRAM_VBAN_LEG_ADDR": DANTE_SUBNET}
# issue 1584: stream-snv followed on 15.12.2026 (`static:10.77.7.24/24`). The issue-1495 NIC-leg -> VLAN-leg move
# tests (test_vban_leg_nic_to_vlan_1495.py, test_vban_leg_move_1495.py) replay that move with the DHCP Dante leg
# the box had after issue 1553, so their copy carries this pre-1584 DHCP fact; their static-leg variants name
# `static:` explicitly.
STREAM_SNV_PRE_1584 = {"STRIH_PROGRAM_VBAN_LEG_ADDR": DANTE_SUBNET}
BOXES = Path(__file__).resolve().parent.parent.parent / "scripts" / "strih-boxes"


def pre_1495_boxes(dest):
    """Copy the box facts to DEST (a new dir) with stream-snv in its pre-issue-1495 shape, the PP boxes in
    their pre-issue-1536 shape (every box's program on obs-vban) and strih-snv's Dante leg in its pre-issue-1584
    DHCP shape; return DEST."""
    import re
    import shutil
    dest = Path(dest)
    shutil.copytree(BOXES, dest)
    for box, pairs in ((("stream-snv", STREAM_SNV_PRE_1495), ("strih-snv", STRIH_SNV_PRE_1584))
                       + tuple(PP_PRE_1536.items())):
        f = dest / ("%s.env" % box)
        t = f.read_text()
        for k, v in pairs.items():
            t, n = re.subn(r"(?m)^%s=.*$" % k, "%s=%s" % (k, v), t)
            assert n == 1, (box, k)
        f.write_text(t)
    return dest


_PRE_1495_DIR = None


def pre_1495_boxes_dir():
    """One shared pre-issue-1495 copy per test process (removed at exit)."""
    global _PRE_1495_DIR
    if _PRE_1495_DIR is None:
        import tempfile
        _PRE_1495_DIR = tempfile.TemporaryDirectory(prefix="boxes-pre-1495-")
        pre_1495_boxes(Path(_PRE_1495_DIR.name) / "boxes")
    return str(Path(_PRE_1495_DIR.name) / "boxes")


def pp_pre_1536_boxes(dest):
    """Copy the box facts to DEST (a new dir) with ONLY the PP boxes in their pre-issue-1536 VBAN shape (the
    SNV boxes stay as they are); return DEST."""
    import re
    import shutil
    dest = Path(dest)
    shutil.copytree(BOXES, dest)
    for box, pairs in PP_PRE_1536.items():
        f = dest / ("%s.env" % box)
        t = f.read_text()
        for k, v in pairs.items():
            t, n = re.subn(r"(?m)^%s=.*$" % k, "%s=%s" % (k, v), t)
            assert n == 1, (box, k)
        f.write_text(t)
    return dest


_PP_PRE_1536_DIR = None


def pp_pre_1536_boxes_dir():
    """One shared pre-issue-1536 PP copy per test process (removed at exit)."""
    global _PP_PRE_1536_DIR
    if _PP_PRE_1536_DIR is None:
        import tempfile
        _PP_PRE_1536_DIR = tempfile.TemporaryDirectory(prefix="boxes-pp-pre-1536-")
        pp_pre_1536_boxes(Path(_PP_PRE_1536_DIR.name) / "boxes")
    return str(Path(_PP_PRE_1536_DIR.name) / "boxes")


def install(bin_dir, state_path, proc_sys):
    """Write the fakes into BIN_DIR; return the env additions."""
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, body in (("nmcli", NMCLI), ("ip", IP), ("nft", NFT.replace("%(render)s", RENDER_SRC)),
                       ("systemctl", SYSTEMCTL.replace("%(render)s", RENDER_SRC)), ("sysctl", SYSCTL),
                       ("arping", ARPING), ("pgrep", PGREP), ("unshare", UNSHARE)):
        f = bin_dir / name
        f.write_text("#!%s\n%s" % (sys.executable, body))
        f.chmod(0o755)
    return {"FAKE_STATE": str(state_path), "FAKE_PROC_SYS": str(proc_sys)}


def new_state(path, **over):
    s = {"profiles": [], "active": {}, "applied": {}, "carrier": {}, "dhcp": {},
         "nft_render": None, "nft_counters": [[0, 0]], "nft_calls": 0, "units": {},
         "log": []}
    s.update(over)
    Path(path).write_text(json.dumps(s))
    return s


def read_state(path):
    return json.loads(Path(path).read_text())


def write_state(path, s):
    Path(path).write_text(json.dumps(s))


def calls(state, tool, *prefix):
    """Every logged argv of TOOL whose argv (after any `--wait N`) starts with PREFIX."""
    out = []
    for c in state["log"]:
        if c[0] != tool:
            continue
        rest = c[1:]
        if rest[:1] == ["--wait"]:
            rest = rest[2:]
        if list(rest[:len(prefix)]) == list(prefix):
            out.append(rest)
    return out


def write_proc(proc_sys, iface, ignore, announce):
    d = Path(proc_sys) / "net" / "ipv4" / "conf" / iface
    d.mkdir(parents=True, exist_ok=True)
    (d / "arp_ignore").write_text("%s\n" % ignore)
    (d / "arp_announce").write_text("%s\n" % announce)


def os_env_without(keys):
    return {k: v for k, v in os.environ.items() if k not in keys}
