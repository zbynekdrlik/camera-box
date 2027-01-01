#!/usr/bin/env python3
"""issue 1602: grade one media box's machine service (`mediabox-status`, :8893) against the box facts.

stdin = what scripts/lib/mediabox-status.sh mediabox_status_gather_snippet read on the box (`KEY value`
lines). stdout = one `OK|text`, `NOTE|text` or `FAIL|text` line per check. The ONE grader of the live
deploy's read-back, verify-device.sh and verify-strih.sh. Pure: it reads stdin and the facts, nothing else.

The check this exists for: every unit of every service the box's fact DECLARES must be installed on the
box. mediabox-besiedka-snv declared dsync and ran a day without it (14.-15.12.2026); nothing compared.

Usage: mediabox_status_grade.py --box NAME --root TREE [--want-sha SHA256]
Exit 0 with rows (a FAIL is a row, not an exit code); 1 when the facts of NAME do not load.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import mediabox_manifest as mm

APP_DIR = "/etc/mediabox"
# The services no operator switches off: installed but masked or not running is a fault. The other ones have
# their own on/off (contract v2 section 3) or follow the rig mode, so only their installation is graded here.
ALWAYS_ON = ("dsync", "mediabox-status")


def clean(value, limit=200):
    """Text from the box on one row: printable, no row separator, bounded."""
    return "".join(c if c.isprintable() and c != "|" else "?" for c in str(value))[:limit]


def without_lease(ident):
    """The identity without the address the Dante lease hook added (a lease is not a drift)."""
    if not isinstance(ident, dict) or ident.get("dante") != "dhcp" or "dante_address" not in ident:
        return ident
    out = {k: v for k, v in ident.items() if k != "dante_address"}
    if isinstance(out.get("addresses"), list):
        out["addresses"] = [a for a in out["addresses"] if a != ident["dante_address"]]
    return out


def parse_block(text):
    """(`KEY` -> value, [(service, unit, load state, active state)])."""
    facts, units = {}, []
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        if key == "UNIT":
            words = value.split()
            if len(words) == 4:
                units.append(tuple(words))
        elif key:
            facts.setdefault(key, value.strip())
    return facts, units


def load_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def grade(block, name, want_manifest, want_ident, want_unit_sha, want_sha=None, want_hook_sha=None,
          want_awake_sha=None, want_cut_sha=None, want_update_sha=None):
    """The rows [(OK|NOTE|FAIL, text)] of box NAME (pure)."""
    facts, units = parse_block(block)
    rows = []

    def row(ok, good, bad):
        rows.append(("OK", good) if ok else ("FAIL", bad))

    # the binary and its record
    sha, rec, src = (facts.get(k, "") for k in ("SHA", "RECORDSHA", "SOURCE"))
    if sha in ("", "none"):
        rows.append(("FAIL", f"{name} declares mediabox-status, but /usr/local/bin/mediabox-status is not installed"))
    elif want_sha and sha != want_sha:
        rows.append(("FAIL", f"the installed mediabox-status is {clean(sha, 12)}, not the deployed {want_sha[:12]}"))
    elif rec != sha:
        rows.append(("FAIL", f"the installed mediabox-status ({clean(sha, 12)}) is not the recorded one "
                             f"({clean(rec, 12) or 'no record'}, {APP_DIR}/mediabox-status.release)"))
    else:
        rows.append(("OK", f"mediabox-status {clean(sha, 12)} installed, from {clean(src) or 'an unnamed source'}"))
    row(facts.get("UNITSHA") == want_unit_sha, "mediabox-status.service is this tree's unit",
        "mediabox-status.service is missing or not this tree's systemd/mediabox-status.service")

    # the two generated files
    got = load_json(facts.get("MACHINE", ""))
    row(without_lease(got) == want_ident, f"machine.json names {name} as the facts do",
        f"{APP_DIR}/machine.json is missing or not what the facts of {name} generate")
    if want_ident["dante"] == "dhcp" and not (isinstance(got, dict) and got.get("dante_address")):
        rows.append(("NOTE", f"{name} has a DHCP Dante leg and machine.json holds no leased address yet"))
    if want_hook_sha:
        row(facts.get("HOOK") == want_hook_sha, "the Dante lease hook is installed",
            "the Dante lease hook is missing or not this tree's: a new lease would not reach machine.json")
    row(load_json(facts.get("SERVICES", "")) == want_manifest, "services.json is what the facts generate",
        f"{APP_DIR}/services.json is missing or not what the facts of {name} generate")

    enabled, active = facts.get("ENABLED", "none"), facts.get("ACTIVE", "none")
    row(enabled == "enabled" and active == "active", "mediabox-status is enabled and running",
        f"mediabox-status is {clean(enabled)} / {clean(active)}, want enabled / active")

    # issue 1614: nothing on the box sleeps or saves power, read live; the boot run is one of the units below
    if want_awake_sha:
        row(facts.get("AWAKESHA") == want_awake_sha, "rig-awake (script, unit, udev rules) is this tree's",
            "rig-awake is missing or not this tree's: the box may sleep after its next boot (issue 1614)")
        said = facts.get("AWAKE", "")
        row(said.startswith("rig-awake: OK"), clean(said, 300),
            f"the box can sleep or save power (issue 1614): {clean(said, 1500) or 'its check gave no answer'}")

    # issue 1615: the box comes back by itself after a power cut, a crash or a freeze, read live
    if want_cut_sha:
        row(facts.get("CUTSHA") == want_cut_sha, "power-cut (script, unit) is this tree's",
            "power-cut is missing or not this tree's: the box may not come back after a power cut (issue 1615)")
        said = facts.get("CUT", "")
        row(said.startswith("power-cut: OK"), clean(said, 300),
            f"the box may not come back after a power cut (issue 1615): {clean(said, 1500) or 'its check gave no answer'}")

    # issue 1791: the box fetches the list of the versions it should run; whether the timer runs is a unit row below
    if want_update_sha:
        row(facts.get("UPDATESHA") == want_update_sha, "mediabox-update (script, unit, timer) is this tree's",
            "mediabox-update is missing or not this tree's: the box does not learn which versions it should run (issue 1791)")

    # every declared service: its units on the box, whatever the agent says
    seen = {(sid, unit): states for sid, unit, *states in units}
    every = True
    for svc in want_manifest["services"]:
        for unit in svc["units"]:
            load, running = seen.get((svc["id"], unit), ("unread", "unread"))
            if load == "loaded":
                # the agent's own state is the row above
                if svc["id"] in ALWAYS_ON and unit != "mediabox-status.service" and running != "active":
                    rows.append(("FAIL", f"{name} declares {svc['id']}, but {unit} is {clean(running)}, want active"))
                continue
            every = False
            if load == "masked":
                rows.append(("FAIL" if svc["id"] in ALWAYS_ON else "NOTE",
                             f"{name} declares {svc['id']}, and its unit {unit} is masked on the box"))
            elif load == "unreadable":
                rows.append(("FAIL", f"{name} declares {svc['id']}, but whether {unit} is installed cannot be read by this login: run it as root"))
            else:
                rows.append(("FAIL", f"{name} declares {svc['id']}, but its unit {unit} is not installed ({clean(load)})"))
    if every:
        rows.append(("OK", "every declared service is installed: " + " ".join(s["id"] for s in want_manifest["services"])))

    rows.extend(grade_api(facts.get("API", ""), want_manifest, want_ident))
    return rows


def grade_api(raw, want_manifest, want_ident):
    """The rows of the GET :8893/api/status body."""
    url = f":{mm.AGENT_PORT}{mm.AGENT_PATH}"
    if not raw:
        return [("FAIL", f"{url} does not answer on {want_ident['addresses'][0]}")]
    doc = load_json(raw)
    if not isinstance(doc, dict):
        return [("FAIL", f"{url} answers no JSON object")]
    bad = []
    if doc.get("app") != mm.AGENT_APP or type(doc.get("contract")) is not int or doc["contract"] != 2:
        bad.append(f"answers app {clean(doc.get('app'))}, contract {clean(doc.get('contract'))}, want machine, 2")
    machine = doc.get("machine")
    machine = machine if isinstance(machine, dict) else {}
    if machine.get("name") != want_ident["name"]:
        bad.append(f"names machine {clean(machine.get('name'))}, want {want_ident['name']}")
    addrs = machine.get("addresses")
    addrs = addrs if isinstance(addrs, list) else []
    missing = [a for a in want_ident["addresses"] if a not in addrs]
    if missing:
        bad.append(f"lacks the address {' '.join(missing)}")
    extra = [a for a in addrs if a not in want_ident["addresses"]]
    if len(extra) > (1 if want_ident["dante"] == "dhcp" else 0):
        bad.append(f"lists addresses the facts do not have: {clean(' '.join(map(str, extra)))}")
    listed = doc.get("services")
    listed = [s.get("id") for s in listed if isinstance(s, dict)] if isinstance(listed, list) else []
    for svc in want_manifest["services"]:
        if svc["id"] not in listed:
            bad.append(f"does not list the declared service {svc['id']}")
    if doc.get("health") == "bad":
        bad.append("reads health bad")
    problems = doc.get("problems")
    problems = [clean(p) for p in problems] if isinstance(problems, list) else []
    # an agent that gets no answer from systemd says nothing true about any unit
    bad += [p for p in problems if "cannot read " in p and ": systemctl " in p]
    problems = [p for p in problems if p not in bad]
    if bad:
        return [("FAIL", f"{url} {b}") for b in bad] + [("NOTE", f"the box says: {p}") for p in problems]
    rows = [("OK", f"{url}: contract 2, machine {want_ident['name']} ({' '.join(map(clean, addrs))}), "
                   f"version {clean(doc.get('version'))}, health {clean(doc.get('health'))}, "
                   f"services {' '.join(map(clean, listed))}")]
    return rows + [("NOTE", f"the box says: {p}") for p in problems]


def dante_net(root, name):
    """The subnet of NAME's DHCP Dante leg (its strih fact `dhcp:<net>`), "" when it has none."""
    fact = Path(root) / "scripts" / "strih-boxes" / f"{name}.env"
    if not fact.is_file():
        return ""
    for line in fact.read_text(encoding="utf-8").splitlines():
        if line.startswith("STRIH_PROGRAM_VBAN_LEG_ADDR=dhcp:"):
            return line.partition("dhcp:")[2].strip()
    return ""


def lease_hook(root, net):
    """The bytes mediabox_status_stage installs as the Dante lease hook for the subnet NET."""
    src = (Path(root) / "scripts" / "mediabox-dante-lease.py").read_bytes()
    return src.replace(b"__DANTE_NET__", net.encode())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--box", required=True)
    ap.add_argument("--root", required=True, help="the tree that holds scripts/ and systemd/")
    ap.add_argument("--want-sha")
    ap.add_argument("--print-dante-net", action="store_true")
    args = ap.parse_args(argv)
    try:
        services, boxes = mm.load_facts(Path(args.root) / "scripts")
    except mm.FactError as e:
        print(f"mediabox-status-grade: {e}", file=sys.stderr)
        return 1
    if args.box not in boxes:
        print(f"mediabox-status-grade: no box fact scripts/mediabox-boxes/{args.box}.env", file=sys.stderr)
        return 1
    ident = mm.identity(args.box, boxes)
    net = dante_net(args.root, args.box) if ident["dante"] == "dhcp" else ""
    if args.print_dante_net:
        print(net)
        return 0
    unit = (Path(args.root) / "systemd" / "mediabox-status.service").read_bytes()
    awake = b"".join((Path(args.root) / p).read_bytes()
                     for p in ("scripts/rig-awake.sh", "systemd/rig-awake.service", "systemd/99-rig-awake.rules"))
    cut = b"".join((Path(args.root) / p).read_bytes() for p in ("scripts/power-cut.sh", "systemd/power-cut.service"))
    update = b"".join((Path(args.root) / p).read_bytes() for p in (
        "scripts/mediabox-update.sh", "systemd/mediabox-update.service", "systemd/mediabox-update.timer"))
    want_hook = hashlib.sha256(lease_hook(args.root, net)).hexdigest() if net else None
    for state, text in grade(sys.stdin.read(), args.box, mm.manifest(args.box, services, boxes), ident,
                             hashlib.sha256(unit).hexdigest(), args.want_sha, want_hook, hashlib.sha256(awake).hexdigest(),
                             hashlib.sha256(cut).hexdigest(), hashlib.sha256(update).hexdigest()):
        print(f"{state}|{text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
