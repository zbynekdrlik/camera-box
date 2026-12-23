#!/usr/bin/env python3
"""issue 1602: a media box's two generated files, from the box facts: its services manifest and its identity.

Every media box (a camera box, an OBS box, a new media box such as mediabox-besiedka-snv) runs the machine
service `crates/mediabox-status` (dcontroller's rig-service contract v2, section 4). Setup writes these two
files to the box from the facts in this repo, never by hand:

  /etc/mediabox/services.json   the manifest: every rig service the box can run (its units, its own status
                                URL, how its version is read) and the venue's machines. Read by the machine
                                service (crates/mediabox-status/src/manifest.rs; a Rust test runs THIS program
                                over the real facts and loads every manifest it writes).
  /etc/mediabox/machine.json    the machine identity of contract v2 section 2: {name, venue, addresses}, plus
                                the box's Dante leg (dante: none | dhcp | fixed, dante_address when known).
                                Every service on the box takes machine.name / machine.addresses from it.

The facts (parsed, never sourced -- the grammar of scripts/strih-boxes/*.env):

  scripts/mediabox-services/<id>.env   one file per SERVICE; the stem is its stable `id` (the manifest key):
    SERVICE_APP         the app's name (lower-case word)
    SERVICE_UNITS       its systemd unit(s), space-separated; the FIRST is the main unit (its ActiveState
                        is the service's `active` in the machine status)
    SERVICE_SCOPE       system | user:<name>  (the system manager, or <name>'s user manager)
    SERVICE_STATUS      none | lan:<port><path> | local:<port><path>
                        lan   = served on the box's LAN address: the machine service reads it there
                                (`probe_url`); a <path> of /api/status (the contract's status) is also
                                its `status_url` for dcontroller's Map
                        local = bound to the loopback only: read on 127.0.0.1, no status_url
    SERVICE_VERSION     status                (the `version` field of its status JSON)
                      | command:<abs path> [args]  (the last word of the first line it prints)
                      | file:<abs path> [key]      (the `key=` line's value, or the first line)
                      | self                  (the machine service's own build; only mediabox-status)
    Whether a service is on or off is its own (contract v2 section 3): no fact here.

  scripts/mediabox-boxes/<name>.env    one file per BOX; the stem is its node name:
    MEDIABOX_NAME       = the stem: the box's node name everywhere else (cam2, strih-snv, ...)
    MEDIABOX_VENUE      its venue (snv, pp, ...); `GET /api/machines` lists the venue's boxes
    MEDIABOX_LAN_IP     its LAN (control) address: the status URLs are built on it; `strih-fact` = the
                        STRIH_IP of scripts/strih-boxes/<name>.env (an OBS box's address lives ONLY there,
                        the issue-1584 one-fact rule), never a second copy here
    MEDIABOX_DANTE_IP   none | dhcp | <IPv4> | strih-fact (an OBS box: from STRIH_PROGRAM_VBAN_LEG_ADDR of its
                        strih fact -- static:<IPv4>/<len> = that address, dhcp:<net> = dhcp, none = none):
                        its address on the Dante network. none = no Dante leg; dhcp =
                        a leg that takes its address by DHCP (the owner's rule for every Dante leg), so no
                        address can be written into the identity file; an IPv4 = a fixed address, written.
    MEDIABOX_SERVICES   the ids of the services it can run, space-separated; must include mediabox-status

  A display box (no camera-box, no obs) also carries its network, written to the box by scripts/mediabox-net.sh
  (issue 1598). Both groups are all or nothing:
    MEDIABOX_LAN_MAC      the MAC of the port that carries MEDIABOX_LAN_IP (lower case; finds the NIC)
    MEDIABOX_LAN_PREFIX   the LAN's prefix length          MEDIABOX_LAN_GATEWAY  the default route
    MEDIABOX_LAN_DNS      its one name server
    MEDIABOX_DANTE_VLAN   with a fixed MEDIABOX_DANTE_IP: the tagged VLAN id of the Dante leg on that port
    MEDIABOX_DANTE_PREFIX its prefix length (no gateway, no DNS on that leg: there is no fact for one)

Every other key is required; an unknown, duplicate or missing key, an unsafe character, an unknown service id, a
malformed value or two services of one box on the same status port refuses the load (exit 1, one named line
per problem on stderr). Nothing is guessed.

Usage:
  mediabox_manifest.py --box NAME --out-dir DIR             DIR/services.json + DIR/machine.json of one box
  mediabox_manifest.py --box NAME --print services|machine  one of them on stdout
  mediabox_manifest.py --box NAME --print net               its network facts as JSON (exit 1 when it has none)
  mediabox_manifest.py --all-dir DIR                        DIR/<name>/services.json + machine.json, every box
  mediabox_manifest.py --check                              load + validate every fact, write nothing
  --facts-root DIR    the directory holding mediabox-services/ and mediabox-boxes/ (default: $MEDIABOX_FACTS_ROOT, which
                        the tests set, else this script's)
"""
import argparse
import ipaddress
import json
import os
import re
import sys
import tempfile
from pathlib import Path

SCHEMA = 1
AGENT_ID = "mediabox-status"
AGENT_APP = "machine"
AGENT_PORT = 8893
AGENT_PATH = "/api/status"
# Characters a fact value may never carry (scripts/lib/strih-box-facts.sh STRIH_BOX_UNSAFE_CHARS).
UNSAFE = set("$`\\\"';|&<>*?!{}[]~#")
SERVICE_KEYS = (
    "SERVICE_APP",
    "SERVICE_UNITS",
    "SERVICE_SCOPE",
    "SERVICE_STATUS",
    "SERVICE_VERSION",
)
BOX_KEYS = ("MEDIABOX_NAME", "MEDIABOX_VENUE", "MEDIABOX_LAN_IP", "MEDIABOX_DANTE_IP", "MEDIABOX_SERVICES")
LAN_KEYS = ("MEDIABOX_LAN_MAC", "MEDIABOX_LAN_PREFIX", "MEDIABOX_LAN_GATEWAY", "MEDIABOX_LAN_DNS")
DANTE_KEYS = ("MEDIABOX_DANTE_VLAN", "MEDIABOX_DANTE_PREFIX")
# issue 1614: nothing on a rig box saves power unless the OWNER named an exception for that box. Optional; each
# word one exception rig-awake knows (scripts/rig-awake.sh reads them from /etc/rig-awake.conf).
POWER_KEYS = ("MEDIABOX_POWER_EXCEPTIONS",)
POWER_EXCEPTIONS = {"amd-gpu-auto": "AMD_GPU_LEVEL=auto"}   # owner 18.12.2026 for stream-pp (issue 1553)
# services whose setup owns the box's network: such a box carries no network facts here
OWN_NETWORK = ("vcapture", "obs")
MAC = re.compile(r"^[0-9a-f][02468ace](:[0-9a-f]{2}){5}$")
NUMBER = re.compile(r"^[1-9][0-9]{0,3}$")
WORD = re.compile(r"^[a-z0-9][a-z0-9-]*$")
VENUE = re.compile(r"^[a-z][a-z0-9]*$")
USER = re.compile(r"^[a-z_][a-z0-9_-]*$")
UNIT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9@._:-]*\.(service|socket|timer|path|target)$")
STATUS = re.compile(r"^(lan|local):([0-9]{1,5})(/[A-Za-z0-9._/-]*)$")
ABS_PATH = re.compile(r"^/[A-Za-z0-9._/+-]+$")
ARG = re.compile(r"^[A-Za-z0-9._/=:+-]+$")
FILE_KEY = re.compile(r"^[A-Za-z0-9_.-]+$")


class FactError(Exception):
    """One or more fact problems, each a full line naming the file and the fact."""

    def __init__(self, problems):
        super().__init__("\n".join(problems))
        self.problems = list(problems)


def parse_env(path, keys, groups=()):
    """KEY=value lines of PATH -> dict, or the list of problems (unknown / duplicate / missing / unsafe).
    Each of GROUPS is optional as a whole: one key of it makes the rest of it required."""
    values, problems, seen = {}, [], set()
    for n, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            problems.append(f"{path}:{n}: not KEY=value: {raw!r}")
            continue
        if key not in keys and not any(key in g for g in groups):
            problems.append(f"{path}:{n}: unknown fact {key}")
            continue
        if key in seen:
            problems.append(f"{path}:{n}: {key} is set twice")
            continue
        seen.add(key)
        bad = sorted(set(value) & UNSAFE)
        if bad:
            problems.append(f"{path}:{n}: {key} carries the unsafe character(s) {''.join(bad)!r}")
            continue
        values[key] = value
    problems.extend(f"{path}: {key} is missing" for key in keys if key not in seen)
    problems.extend(f"{path}: {key} is missing" for g in groups if seen & set(g) for key in g if key not in seen)
    return values, problems


def parse_status(text):
    """`none` -> None; `lan:8896/video.json` -> ("lan", 8896, "/video.json"); else ValueError."""
    if text == "none":
        return None
    m = STATUS.match(text)
    if not m or not 1 <= int(m.group(2)) <= 65535:
        raise ValueError(f"SERVICE_STATUS {text!r} must be none, lan:<port>/<path> or local:<port>/<path>")
    return (m.group(1), int(m.group(2)), m.group(3))


def abs_path(p):
    """An absolute path the agent accepts (manifest.rs is_abs_path): no `..` part."""
    return bool(ABS_PATH.match(p)) and ".." not in p.split("/")


def parse_version(text):
    """SERVICE_VERSION -> the manifest's `version` object; ValueError for anything else."""
    if text in ("status", "self"):
        return {"from": text}
    kind, _, rest = text.partition(":")
    words = rest.split()
    if kind == "command" and words and abs_path(words[0]) and all(ARG.match(w) for w in words[1:]):
        return {"from": "command", "argv": words}
    if kind == "file" and 1 <= len(words) <= 2 and abs_path(words[0]):
        if len(words) == 2 and not FILE_KEY.match(words[1]):
            raise ValueError(f"SERVICE_VERSION {text!r}: the key {words[1]!r} is not a plain word")
        return {"from": "file", "path": words[0], "key": words[1] if len(words) == 2 else None}
    raise ValueError(
        f"SERVICE_VERSION {text!r} must be status, self, command:<abs path> [args] or file:<abs path> [key]"
    )


def load_service(path):
    """One scripts/mediabox-services/<id>.env -> the service dict (raises FactError)."""
    sid = path.stem
    values, problems = parse_env(path, SERVICE_KEYS)
    if not WORD.match(sid):
        problems.append(f"{path}: the service id {sid!r} (the file name) is not a lower-case word")
    if problems:
        raise FactError(problems)
    svc = {"id": sid}
    if not WORD.match(values["SERVICE_APP"]):
        problems.append(f"{path}: SERVICE_APP {values['SERVICE_APP']!r} is not a lower-case word")
    units = values["SERVICE_UNITS"].split()
    if not units:
        problems.append(f"{path}: SERVICE_UNITS names no unit")
    for u in units:
        if not UNIT.match(u):
            problems.append(f"{path}: SERVICE_UNITS {u!r} is not a unit name (<name>.service|socket|timer|path|target)")
        elif u.rsplit(".", 1)[0].endswith("@"):
            problems.append(f"{path}: SERVICE_UNITS {u!r} is a template (name an instance: <name>@<instance>.<type>)")
    if len(set(units)) != len(units):
        problems.append(f"{path}: SERVICE_UNITS names a unit twice")
    scope = values["SERVICE_SCOPE"]
    user = None
    if scope.startswith("user:") and USER.match(scope[5:]):
        user = scope[5:]
    elif scope != "system":
        problems.append(f"{path}: SERVICE_SCOPE {scope!r} must be system or user:<name>")
    try:
        status = parse_status(values["SERVICE_STATUS"])
    except ValueError as e:
        problems.append(f"{path}: {e}")
        status = None
    try:
        version = parse_version(values["SERVICE_VERSION"])
    except ValueError as e:
        problems.append(f"{path}: {e}")
        version = None
    if version == {"from": "status"} and status is None and values["SERVICE_STATUS"] == "none":
        problems.append(f"{path}: SERVICE_VERSION status needs a SERVICE_STATUS")
    if version == {"from": "self"} and sid != AGENT_ID:
        problems.append(f"{path}: SERVICE_VERSION self is the agent's own ({AGENT_ID}) only")
    if sid == AGENT_ID:
        if version != {"from": "self"}:
            problems.append(f"{path}: the agent's SERVICE_VERSION must be self")
        if values["SERVICE_APP"] != AGENT_APP:
            problems.append(f"{path}: the agent's SERVICE_APP must be {AGENT_APP} (contract v2 section 4)")
        if status != ("lan", AGENT_PORT, AGENT_PATH):
            problems.append(f"{path}: the agent's SERVICE_STATUS must be lan:{AGENT_PORT}{AGENT_PATH}")
    if problems:
        raise FactError(problems)
    svc.update(app=values["SERVICE_APP"], units=units, user=user, status=status, version=version)
    return svc


def rig_ipv4(text):
    """A unicast IPv4 a machine can hold on a rig network: dotted quad, never loopback, link-local,
    unspecified, multicast or the limited broadcast (contract v2 section 2 leaves loopback and
    link-local out; the same set as the agent's is_rig_ipv4 in crates/mediabox-status/src/identity.rs)."""
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return str(addr) == text and not (addr.is_loopback or addr.is_link_local or addr.is_unspecified
                                      or addr.is_multicast
                                      or addr == ipaddress.IPv4Address("255.255.255.255"))


STRIH_FACT = "strih-fact"


def _strih_fact_value(path, name, key, problems):
    """One `KEY=` line of scripts/strih-boxes/<name>.env (the one place an OBS box's network facts live,
    issue 1584); a missing file or line is a named problem, never a guess."""
    fact = path.parent.parent / "strih-boxes" / f"{name}.env"
    try:
        lines = fact.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        problems.append(f"{path}: strih-fact, but {fact} is unreadable ({e.strerror})")
        return None
    found = [ln.split("=", 1)[1] for ln in lines if ln.startswith(f"{key}=")]
    if len(found) != 1:
        problems.append(f"{path}: strih-fact, but {fact} has {len(found)} {key} lines (want 1)")
        return None
    return found[0]


def strih_fact_dante(path, name, problems):
    """`MEDIABOX_DANTE_IP=strih-fact`: the box's Dante leg from STRIH_PROGRAM_VBAN_LEG_ADDR."""
    leg = _strih_fact_value(path, name, "STRIH_PROGRAM_VBAN_LEG_ADDR", problems)
    if leg is None:
        return None
    if leg == "none":
        return "none"
    if leg.startswith("dhcp:"):
        return "dhcp"
    if leg.startswith("static:"):
        return leg.removeprefix("static:").split("/")[0]
    problems.append(f"{path}: strih-fact, but STRIH_PROGRAM_VBAN_LEG_ADDR {leg!r} is not none, dhcp:<net> or static:<ip>/<len>")
    return None


def strih_fact_ip(path, name, problems):
    """`MEDIABOX_LAN_IP=strih-fact`: the STRIH_IP line of scripts/strih-boxes/<name>.env (issue 1584)."""
    return _strih_fact_value(path, name, "STRIH_IP", problems)


def _subnet(path, key, ip, prefix, problems):
    """The IPv4 network of IP/PREFIX, or None + a named problem (a bad prefix, the net or broadcast address)."""
    if not NUMBER.match(prefix) or not 8 <= int(prefix) <= 30:
        problems.append(f"{path}: {key} {prefix!r} is not a prefix length (8..30)")
        return None
    net = ipaddress.IPv4Interface(f"{ip}/{prefix}").network
    if ipaddress.IPv4Address(ip) in (net.network_address, net.broadcast_address):
        problems.append(f"{path}: {ip} is no host address of {net}")
        return None
    return net


def load_net(path, values, ip, dante, problems):
    """The network facts of a display box -> {mac, lan, gateway, dns, dante_vlan, dante}, or None without any
    (or with a problem, which is appended). IP and DANTE are the box's checked addresses."""
    if LAN_KEYS[0] not in values:
        if DANTE_KEYS[0] in values:
            problems.append(f"{path}: {DANTE_KEYS[0]} is set, but {LAN_KEYS[0]} is missing")
        return None
    before = len(problems)
    for sid in OWN_NETWORK:
        if sid in values["MEDIABOX_SERVICES"].split():
            problems.append(f"{path}: a {sid} box has its own network path (its setup script): no {LAN_KEYS[0]} here")
    if not MAC.match(values["MEDIABOX_LAN_MAC"]):
        problems.append(f"{path}: MEDIABOX_LAN_MAC {values['MEDIABOX_LAN_MAC']!r} is not a lower-case unicast MAC")
    gateway, dns = values["MEDIABOX_LAN_GATEWAY"], values["MEDIABOX_LAN_DNS"]
    for key, value in (("MEDIABOX_LAN_GATEWAY", gateway), ("MEDIABOX_LAN_DNS", dns)):
        if not rig_ipv4(value) or value == ip:
            problems.append(f"{path}: {key} {value!r} is not another machine's IPv4 address")
    if len(problems) > before:
        return None
    lan = _subnet(path, "MEDIABOX_LAN_PREFIX", ip, values["MEDIABOX_LAN_PREFIX"], problems)
    if lan is not None and ipaddress.IPv4Address(gateway) not in lan:
        problems.append(f"{path}: MEDIABOX_LAN_GATEWAY {gateway} is not in the LAN {lan}")
    net = {"mac": values["MEDIABOX_LAN_MAC"], "lan": f"{ip}/{values['MEDIABOX_LAN_PREFIX']}", "gateway": gateway,
           "dns": dns, "dante_vlan": None, "dante": None}
    if dante == "dhcp":
        problems.append(f"{path}: the Dante leg of a display box is none or a fixed address, not dhcp")
    elif dante == "none":
        if DANTE_KEYS[0] in values:
            problems.append(f"{path}: {DANTE_KEYS[0]} is set, but there is no fixed MEDIABOX_DANTE_IP")
    elif DANTE_KEYS[0] not in values:
        problems.extend(f"{path}: {key} is missing (the Dante leg {dante})" for key in DANTE_KEYS)
    else:
        vlan = values["MEDIABOX_DANTE_VLAN"]
        if not NUMBER.match(vlan) or int(vlan) > 4094:
            problems.append(f"{path}: MEDIABOX_DANTE_VLAN {vlan!r} is not a VLAN id (1..4094)")
        leg = _subnet(path, "MEDIABOX_DANTE_PREFIX", dante, values["MEDIABOX_DANTE_PREFIX"], problems)
        if leg is not None and lan is not None and leg.overlaps(lan):
            problems.append(f"{path}: the Dante leg {leg} overlaps the LAN {lan}")
        if len(problems) == before:
            net.update(dante_vlan=int(vlan), dante=f"{dante}/{values['MEDIABOX_DANTE_PREFIX']}")
    return net if len(problems) == before else None


def load_box(path):
    """One scripts/mediabox-boxes/<name>.env -> the box dict (raises FactError)."""
    values, problems = parse_env(path, BOX_KEYS, (LAN_KEYS, DANTE_KEYS, POWER_KEYS))
    if problems:
        raise FactError(problems)
    name = values["MEDIABOX_NAME"]
    power = values.get("MEDIABOX_POWER_EXCEPTIONS", "").split()
    for word in power:
        if word not in POWER_EXCEPTIONS:
            problems.append(f"{path}: MEDIABOX_POWER_EXCEPTIONS {word!r} is no exception rig-awake knows "
                            f"({' '.join(sorted(POWER_EXCEPTIONS))})")
    if "MEDIABOX_POWER_EXCEPTIONS" in values and (not power or len(set(power)) != len(power)):
        problems.append(f"{path}: MEDIABOX_POWER_EXCEPTIONS must name each exception once, or be left out")
    if name != path.stem:
        problems.append(f"{path}: MEDIABOX_NAME {name!r} is not the file's name {path.stem!r}")
    if not WORD.match(name):
        problems.append(f"{path}: MEDIABOX_NAME {name!r} is not a lower-case word")
    if not VENUE.match(values["MEDIABOX_VENUE"]):
        problems.append(f"{path}: MEDIABOX_VENUE {values['MEDIABOX_VENUE']!r} is not a lower-case word")
    ip = values["MEDIABOX_LAN_IP"]
    if ip == STRIH_FACT:
        ip = strih_fact_ip(path, name, problems)
    if ip is not None and not rig_ipv4(ip):
        problems.append(f"{path}: MEDIABOX_LAN_IP {ip!r} is not a unicast IPv4 address")
    dante = values["MEDIABOX_DANTE_IP"]
    if dante == STRIH_FACT:
        dante = strih_fact_dante(path, name, problems)
    if dante is None:
        pass
    elif dante not in ("none", "dhcp") and not rig_ipv4(dante):
        problems.append(f"{path}: MEDIABOX_DANTE_IP {dante!r} must be none, dhcp or a unicast IPv4 address")
    elif dante == ip:
        problems.append(f"{path}: MEDIABOX_DANTE_IP is the LAN address {ip}")
    services = values["MEDIABOX_SERVICES"].split()
    if len(set(services)) != len(services):
        problems.append(f"{path}: MEDIABOX_SERVICES names a service twice")
    if AGENT_ID not in services:
        problems.append(f"{path}: MEDIABOX_SERVICES must include {AGENT_ID} (the agent itself)")
    net = None if problems else load_net(path, values, ip, dante, problems)
    if problems:
        raise FactError(problems)
    return {"name": name, "venue": values["MEDIABOX_VENUE"], "lan_ip": ip, "dante_ip": dante,
            "services": services, "net": net, "power_exceptions": power}


def load_facts(root):
    """(services by id, boxes by name) from ROOT/mediabox-services + ROOT/mediabox-boxes; FactError lists
    every problem of every file, plus the cross-file ones (an unknown id, a shared status port)."""
    root = Path(root)
    problems, services, boxes = [], {}, {}
    for kind, loader, store in (("mediabox-services", load_service, services),
                                ("mediabox-boxes", load_box, boxes)):
        files = sorted((root / kind).glob("*.env"))
        if not files:
            problems.append(f"{root / kind}: no *.env fact file")
        for f in files:
            try:
                item = loader(f)
            except FactError as e:
                problems.extend(e.problems)
                continue
            store[f.stem] = item
    for name, box in sorted(boxes.items()):
        ports = {}
        for sid in box["services"]:
            svc = services.get(sid)
            if svc is None:
                problems.append(f"{name}: MEDIABOX_SERVICES names {sid!r}, which has no "
                                f"mediabox-services/{sid}.env")
                continue
            if svc["status"] is not None:
                port = svc["status"][1]
                if port in ports:
                    problems.append(f"{name}: {sid} and {ports[port]} both serve their status on port {port}")
                ports[port] = sid
    if problems:
        raise FactError(problems)
    return services, boxes


CONTRACT_STATUS_PATH = "/api/status"


def status_urls(svc, lan_ip):
    """(status_url, probe_url). probe_url = what the machine service reads (the LAN URL, or the
    loopback one for a local-only status). status_url = the contract's GET /api/status on the LAN,
    which dcontroller reads as such; any other status document (video.json, /api/version,
    /api/state, dsync's /status) is the probe_url only, its host:port still visible there."""
    if svc["status"] is None:
        return None, None
    where, port, path = svc["status"]
    if where == "local":
        return None, f"http://127.0.0.1:{port}{path}"
    url = f"http://{lan_ip}:{port}{path}"
    return (url if path == CONTRACT_STATUS_PATH else None), url


def agent_url(box):
    return f"http://{box['lan_ip']}:{AGENT_PORT}{AGENT_PATH}"


def manifest(name, services, boxes):
    """The manifest dict of box NAME (pure: the loaded facts in, the JSON-ready dict out)."""
    box = boxes[name]
    out = []
    for sid in box["services"]:
        svc = services[sid]
        status_url, probe_url = status_urls(svc, box["lan_ip"])
        out.append({
            "id": sid,
            "app": svc["app"],
            "units": list(svc["units"]),
            "user": svc["user"],
            "status_url": status_url,
            "probe_url": probe_url,
            "version": dict(svc["version"]),
        })
    machines = [
        {"name": b["name"], "status_url": agent_url(b)}
        for b in sorted(boxes.values(), key=lambda b: b["name"])
        if b["venue"] == box["venue"]
    ]
    return {
        "schema": SCHEMA,
        "generated_by": "scripts/mediabox_manifest.py",
        "machine": box["name"],
        "services": out,
        "machines": machines,
    }


def rig_awake_conf(box):
    """/etc/rig-awake.conf of BOX (issue 1614): a header and one line per owner exception; no line = no exception."""
    lines = ["# /etc/rig-awake.conf -- written by camera-box from scripts/mediabox-boxes/%s.env (issue 1614)" % box["name"],
             "# Only the owner names an exception; an empty file = nothing on this box saves power."]
    return "\n".join(lines + [POWER_EXCEPTIONS[w] for w in box["power_exceptions"]]) + "\n"


def identity(name, boxes):
    """The machine identity file of box NAME (contract v2 section 2): its rig name, venue and every
    address the facts give it on the rig's networks (the LAN, and the Dante side when it is fixed),
    plus its Dante leg: "dante" = none | dhcp | fixed and, when fixed, "dante_address". A DHCP leg's
    address is not known here: the lease hook on the box adds it (issue 1602 step 4), and until then
    the machine service warns that machine.addresses lacks its Dante side."""
    box = boxes[name]
    ident = {"name": box["name"], "venue": box["venue"], "addresses": [box["lan_ip"]]}
    if box["dante_ip"] in ("none", "dhcp"):
        ident["dante"] = box["dante_ip"]
    else:
        ident["addresses"].append(box["dante_ip"])
        ident["dante"] = "fixed"
        ident["dante_address"] = box["dante_ip"]
    return ident


def write_box(out_dir, name, services, boxes):
    """DIR/services.json + DIR/machine.json of box NAME."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_atomic(out_dir / "services.json", render(manifest(name, services, boxes)))
    write_atomic(out_dir / "machine.json", render(identity(name, boxes)))


def render(doc):
    return json.dumps(doc, indent=2, sort_keys=False) + "\n"


def write_atomic(path, text):
    """Write TEXT to PATH through a temp file in the same directory + rename (never half a file)."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--facts-root", default=os.environ.get("MEDIABOX_FACTS_ROOT") or str(Path(__file__).resolve().parent))
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--box")
    group.add_argument("--all-dir")
    group.add_argument("--check", action="store_true")
    ap.add_argument("--out-dir")
    ap.add_argument("--print", choices=("services", "machine", "net", "rig-awake"))
    args = ap.parse_args(argv)
    if args.box is None and (args.out_dir or args.print):
        print("mediabox-manifest: --out-dir / --print go with --box", file=sys.stderr)
        return 1
    if args.box is not None and bool(args.out_dir) == bool(args.print):
        print("mediabox-manifest: --box needs exactly one of --out-dir DIR or --print services|machine|net",
              file=sys.stderr)
        return 1
    try:
        services, boxes = load_facts(args.facts_root)
    except FactError as e:
        for p in e.problems:
            print(f"mediabox-manifest: {p}", file=sys.stderr)
        return 1
    if args.check:
        print(f"mediabox-manifest: ok, {len(boxes)} boxes, {len(services)} services")
        return 0
    if args.box is not None:
        if args.box not in boxes:
            print(f"mediabox-manifest: no box {args.box!r} (known: {' '.join(sorted(boxes))})", file=sys.stderr)
            return 1
        if args.print == "services":
            sys.stdout.write(render(manifest(args.box, services, boxes)))
        elif args.print == "machine":
            sys.stdout.write(render(identity(args.box, boxes)))
        elif args.print == "rig-awake":
            sys.stdout.write(rig_awake_conf(boxes[args.box]))
        elif args.print == "net":
            if boxes[args.box]["net"] is None:
                print(f"mediabox-manifest: {args.box} carries no network facts ({LAN_KEYS[0]} ...)", file=sys.stderr)
                return 1
            sys.stdout.write(render(boxes[args.box]["net"]))
        else:
            write_box(args.out_dir, args.box, services, boxes)
        return 0
    for name in sorted(boxes):
        write_box(Path(args.all_dir) / name, name, services, boxes)
    print(f"mediabox-manifest: {len(boxes)} boxes into {args.all_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
