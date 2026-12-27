#!/usr/bin/env python3
"""issue 1659: how much sound the dstack devices on mbc and FOH lost, read over the network.

A dstack device (v0.6.332 and newer, dstack#673) answers a small request on UDP 8700 with its counters since its
start. The E2E reads them before and after the recording; a window is clean when nothing that means a loss rose.
The wire format is dstack's crates/dstack/src/info/loss_figures.rs, version 1. Read-only.

  dante_loss_figures.py read --out FILE NAME=ADDRESS/ID [NAME=ADDRESS/ID ...]     always rc 0, a silent device is noted
  dante_loss_figures.py compare BEFORE AFTER [--verdict FILE] [--no-app NAME]     rc 0 only when every device is clean
ADDRESS is the PC (a name or an address), ID the device on it (16 hex digits, several devices share a PC).
"""
import argparse
import json
import os
import socket
import struct
import sys
import time

PORT = 8700
HEADER = 32
FIELDS = ("run_start_unix_ms", "read_unix_ms", "rx_packets", "rx_gaps", "rx_lost_frames", "rx_last_lost_unix_ms",
          "rx_unicast_drops", "rx_late_packets", "tx_packets", "tx_restarts", "tx_send_errors", "tx_silent_samples",
          "engine_missed", "engine_restarts", "app_missed", "app_late", "app_startup_missed")
BODY = struct.Struct(">HBBI%dQ" % len(FIELDS))
# Each of them is lost sound (dasio on issue 1659, 24.12.2026).
LOSSES = ("rx_gaps", "rx_lost_frames", "rx_late_packets", "tx_restarts", "tx_send_errors", "tx_silent_samples",
          "engine_missed", "engine_restarts", "app_missed", "app_late")


def request(seq):
    return struct.pack(">HHHH", 0xFFFF, HEADER, seq, 0) + bytes(8) + b"Audinate" + bytes.fromhex("0731d5bb00000000")


def parse(datagram, device_id):
    """The figures in DATAGRAM when it is DEVICE_ID's reply, else None. ValueError on another version or length."""
    head, body = datagram[:HEADER], datagram[HEADER:]
    if len(head) < HEADER or head[:2] != b"\xff\xff" or head[8:16] != device_id:
        return None
    if head[24] != 0x07 or head[26:32] != bytes.fromhex("d5ba00000000"):
        return None
    if len(body) != BODY.size or body[:2] != b"\x00\x01":
        raise ValueError("a reply of another version or length (%d bytes)" % len(body))
    _, engine, app, sequence, *values = BODY.unpack(body)
    return dict(zip(FIELDS, values), engine=engine, app=app, sequence=sequence)


def ask(address, device_id, wait=3.0, port=PORT):
    address = socket.gethostbyname(address)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        end, seq = time.monotonic() + wait, 0
        while time.monotonic() < end:
            seq += 1
            s.sendto(request(seq), (address, port))
            again = min(end, time.monotonic() + 0.5)
            while (left := again - time.monotonic()) > 0:
                s.settimeout(left)
                try:
                    data, (sender, _) = s.recvfrom(4096)
                except socket.timeout:
                    break
                if sender == address and (got := parse(data, device_id)):
                    return got
    raise OSError("no answer")


def read(devices, **kw):
    out = {}
    for item in devices:
        name, _, where = item.partition("=")
        address, _, hexid = where.partition("/")
        try:
            out[name] = ask(address, bytes.fromhex(hexid), **kw)
        except (OSError, ValueError) as e:
            out[name] = {"error": str(e)}
    return out


def compare(before, after, no_app=()):
    """{verdict, devices: {name: {verdict, reason, rose}}}: PASS, FAIL (sound was lost) or UNKNOWN (proves nothing).

    NO_APP names the devices whose program hands dstack no counts of its own yet; they are judged by the rest."""
    devices = {}
    for name in sorted(set(before) | set(after)):
        a, b = before.get(name) or {"error": "not read"}, after.get(name) or {"error": "not read"}
        bad = a.get("error") or b.get("error")
        rose = {} if bad else {k: b[k] - a[k] for k in LOSSES if b[k] != a[k]}
        if bad:
            v, why = "UNKNOWN", bad
        elif a["run_start_unix_ms"] != b["run_start_unix_ms"]:
            v, why = "UNKNOWN", "the device started again"
        elif rose:
            v, why = "FAIL", ", ".join("%s +%d" % kv for kv in rose.items())
        elif b["app_startup_missed"] != a["app_startup_missed"]:
            v, why = "UNKNOWN", "an Ableton started or loaded a set"
        elif b["rx_packets"] <= a["rx_packets"]:
            v, why = "UNKNOWN", "it received nothing"
        elif not b["app"]:
            v, why = ("PASS", "no counts of its program yet") if name in no_app else ("UNKNOWN", "no counts of its Ableton")
        else:
            v, why = "PASS", ""
        devices[name] = {"verdict": v, "reason": why, "rose": rose}
    seen = [d["verdict"] for d in devices.values()]
    verdict = "FAIL" if "FAIL" in seen else "PASS" if seen and set(seen) == {"PASS"} else "UNKNOWN"
    return {"verdict": verdict, "devices": devices}


def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("--out", required=True)
    r.add_argument("device", nargs="+")
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--verdict")
    c.add_argument("--no-app", action="append", default=[], metavar="NAME")
    a = p.parse_args(argv)
    if a.cmd == "read":
        got = read(a.device)
        with open(a.out, "w") as f:
            json.dump(got, f, indent=1)
        for name, d in got.items():
            print("    [dante-loss] %s: %s" % (name, d.get("error") or "read, %d packets so far" % d["rx_packets"]))
        return 0
    out = compare(_load(a.before), _load(a.after), a.no_app)
    for name, d in out["devices"].items():
        print("    [dante-loss] %s: %s %s" % (name, d["verdict"], d["reason"]))
    if a.verdict:
        doc = _load(a.verdict)
        doc["dante_loss"] = dict(out, **{"pass": out["verdict"] == "PASS", "gates_overall_pass": True})
        with open(a.verdict + ".tmp", "w") as f:
            json.dump(doc, f, indent=1)
        os.replace(a.verdict + ".tmp", a.verdict)
    return 0 if out["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
