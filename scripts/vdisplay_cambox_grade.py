#!/usr/bin/env python3
"""vstack issue 51 (tracked on issue 1599): grade vstack's vdisplay on one camera box.

The ONE grader of scripts/vdisplay-install.sh --verify / --apply and of verify-device.sh (bg). Pure: it reads
stdin, its arguments and the two files of `capture`, nothing else.

  declared   --box B --ports P --source S --sound A --bandwidth W --binary-sha X --unit-sha Y --version V
             [--want-picture]   stdin = the gather of scripts/lib/vdisplay-cambox.sh (`KEY value` lines)
  undeclared --box B            the same gather of a box whose fact does not name vdisplay
  ports                         stdin = a vdisplay config -> its enabled screens, comma-separated
  capture A B                   two reads of the box's :8896/video.json -> one row

stdout = `OK|text`, `NOTE|text` or `FAIL|text` rows; exit 0 with rows (a FAIL is a row, not an exit code).
"""
import argparse
import json
import sys

import vdisplay_readback as rb

FILES = {"BIN": "binary", "UNIT": "unit"}
# One lost frame in a run is named, not failed: cam1 (15.12.2026) read 1 of 35778 with one source and 0 of 36112
# without vdisplay, which a single run cannot tell apart. Three sources read 27 of 36002 (7.5 per 10000).
LOST_PER_10000 = 1.0


def clean(value, limit=300):
    """Text from the box on one row: printable, no row separator, bounded."""
    return "".join(c if c.isprintable() and c != "|" else "?" for c in str(value))[:limit]


def parse(text):
    out = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        out[key] = value.strip()
    return out


def load(text):
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def screens(cfg):
    """{port: (source, sound source, pcm, bandwidth)} of the ENABLED screens; {} for a config that has none."""
    out = {}
    raw = (cfg or {}).get("screens")
    for port, s in (raw if isinstance(raw, dict) else {}).items():
        if isinstance(s, dict) and s.get("enabled", True):
            v, a = s.get("video") or {}, s.get("audio") or {}
            out[port] = (v.get("ndi_source"), a.get("source"), a.get("pcm"), v.get("bandwidth"))
    return out


def declared_screens(source, ports):
    """{port: (source, wall_reserve_ms, part)} of a row's source field: one source for every port, or
    `wall MS: A; B`, where `A @WxH+X+Y` is only that part of A's picture."""
    if not source.startswith("wall "):
        return dict.fromkeys(ports, (source, None, None))
    head, _, names = source.partition(": ")
    return dict(zip(ports, ((n.partition(" @")[0], int(head[5:]), n.partition(" @")[2] or None) for n in names.split("; "))))


def cores(text):
    out = set()
    for part in text.replace(" ", ",").split(","):
        lo, _, hi = part.partition("-")
        if lo:
            out.update(range(int(lo), int(hi or lo) + 1))
    return out


def undeclared(got, box):
    present = [n for n, k in (("the binary", "BIN"), ("the unit", "UNIT")) if got.get(k, "none") != "none"]
    present += [n for n, k in (("the unit drop-in", "DROPIN"), ("the display-owner drop-in", "OWNER")) if got.get(k, "none") != "none"]
    present += ["the config"] if got.get("CONFIG") else []
    present += ["the service"] if got.get("LOADED") == "yes" else []
    if "ROOT" not in got:
        return [("FAIL", f"{box} gave no reading")]
    if present:
        return [("FAIL", f"{box} does not declare vdisplay, but carries {', '.join(present)}: the switch back was not applied")]
    return [("OK", f"{box} does not declare vdisplay and has none")]


def config_faults(cfg, a, hk):
    """What the installed config says besides the declared row."""
    got, out = screens(cfg), []
    ports = sorted(got) if a.ports == "auto" else a.ports.split(",")
    if sorted(got) != sorted(ports) or (a.ports == "auto" and len(got) != 1):
        out.append(f"ports {', '.join(sorted(got)) or 'none'} (declared {a.ports})")
    want_of = declared_screens(a.source, ports)
    for n, port in enumerate(ports):
        src, sound, pcm, bw = got.get(port, (None,) * 4)
        want_src, want_ms, want_part = want_of[port]
        if src != want_src or bw != a.bandwidth:
            out.append(f"{port} shows {src!r} at {bw} (declared {want_src!r} at {a.bandwidth})")
        screen = ((cfg or {}).get("screens") or {}).get(port, {})
        video, card = screen.get("video") or {}, (screen.get("output") or {}).get("card", "auto")
        if card != "auto":
            out.append(f"{port} card {card} (its number changes from boot to boot: auto)")
        ms = video.get("wall_reserve_ms")
        if video.get("part") != want_part:
            out.append(f"{port} part {video.get('part')} (declared {want_part})")
        if ms != want_ms:
            out.append(f"{port} wall_reserve_ms {ms} (declared {want_ms})")
        want = "off" if a.sound == "off" or n else "ndi"
        if sound != want or (want == "ndi" and a.sound != "auto" and pcm != a.sound):
            out.append(f"{port} sound {sound} on {pcm} (declared {a.sound if not n else 'off'})")
    if not hk or (cfg or {}).get("cpus") != sorted(hk):
        out.append(f"cores {(cfg or {}).get('cpus')} (the box's housekeeping cores: {sorted(hk)})")
    return out


def declared(got, a):
    rows = []

    def check(good, ok, bad):
        rows.append(("OK", ok) if good else ("FAIL", bad))

    if "ROOT" not in got:
        return [("FAIL", f"{a.box} gave no reading")]
    if all(got.get(k, "none") == "none" for k in ("BIN", "UNIT", "OWNER")):
        return [("FAIL", f"{a.box} declares vdisplay, which is not installed")]
    hk = cores(got.get("HK", ""))
    check(got["ROOT"] == "ro", "the root is read-only", f"the root is not read-only (it reads {clean(got['ROOT'])})")
    for key, want in (("BIN", a.binary_sha), ("UNIT", a.unit_sha)):
        check(got.get(key) == want, f"the {FILES[key]} is v{a.version}'s", f"the {FILES[key]} is not the pinned v{a.version}'s (sha256 {clean(got.get(key))})")
    for key, what in (("DROPIN", "unit drop-in"), ("OWNER", "display-owner drop-in of camera-box")):
        check(got.get(key) == "same", f"the {what} is this tree's", f"the {what} reads {clean(got.get(key))}")
    cfg = load(got.get("CONFIG", ""))
    faults = config_faults(cfg, a, hk)
    check(not faults, f"the config is the declared one: {a.source} on {', '.join(sorted(screens(cfg)))}, sound {a.sound}, cores {got.get('HK')}",
          "the config is not the declared one: " + clean("; ".join(faults), 600))
    place, _, fstype = got.get("PLACE", "").partition(" ")
    check(place == "ours" and fstype == "ext4", "its on/off is kept on the persistent partition",
          f"the state place reads '{clean(place) or 'none'}', mounted from '{clean(fstype) or 'none'}': vdisplay forgets an off at a reboot (issue 1602)")
    active = got.get("ACTIVE") == "active"
    check(got.get("ENABLED") == "enabled", "vdisplay.service is enabled", f"vdisplay.service is not enabled ({clean(got.get('ENABLED'))})")
    check(active, "vdisplay.service is running", f"vdisplay.service is not running ({clean(got.get('ACTIVE'))})")
    cam = got.get("CAMERA")
    check(cam == "dark", "vdisplay owns the HDMI: the running camera-box has no preview",
          f"two programs may draw on the HDMI: the running camera-box reads '{clean(cam)}', not dark")
    painter = got.get("PAINTER", "")
    check(painter not in ("active", "activating"), "no rig painter holds the HDMI", "the rig painter (cam2-painter) runs beside vdisplay")
    if active:
        try:
            threads = cores(got.get("THREADS", ""))
        except ValueError:
            threads = set()
        check(bool(threads) and bool(hk) and threads <= hk, f"every thread stays on the cores {got.get('HK')}",
              f"a vdisplay thread may run on core(s) {sorted(threads - hk) or 'unread'} outside the housekeeping cores {clean(got.get('HK'))}: the capture loses frames")
        rows += running(got, a, cfg)
    return rows


def running(got, a, cfg):
    rows = []
    run = load(got.get("RUNCONFIG", ""))
    live = screens(run)
    names = sorted({str(v[0]) for v in live.values()})
    if len(names) > 1 and not a.source.startswith("wall "):
        rows.append(("FAIL", f"{len(names)} NDI sources run ({clean(', '.join(names))}): more than one costs captured frames until vdisplay "
                             "has its fps backoff (vstack issue 51); --apply puts the declared one back"))
    elif run != cfg:
        rows.append(("NOTE", "a setting saved over the API runs, gone at the next --apply or reboot: "
                     + clean("; ".join(f"{p} {v[0]} sound {v[1]}" for p, v in sorted(live.items())) or "no screen")))
    one, two = load(got.get("API1", "")), load(got.get("API2", ""))
    if not two:
        return rows + [("FAIL", "vdisplay's API on :8790 does not answer on the box")]
    if two.get("version") != a.version:
        rows.append(("FAIL", f"the running vdisplay is {clean(two.get('version'))}, the pin is {a.version}"))
    if two.get("config_error"):
        rows.append(("FAIL", f"vdisplay refused its config: {clean(two['config_error'])}"))
    if two.get("state") == "off":
        return rows + [("NOTE", "vdisplay is switched off by its own on/off: no picture is expected")]
    soft = "FAIL" if a.want_picture else "NOTE"
    for n, port in enumerate(sorted(live) if a.ports == "auto" else a.ports.split(",")):
        source = live.get(port, (a.source,))[0]
        ok, why = rb.flowing(one or {}, two, port, source, sound=a.sound != "off" and n == 0)
        rows.append(("OK", clean(why)) if ok else (soft, "the picture does not flow: " + clean(why)))
    if two.get("health") == "bad":
        rows.append((soft, "vdisplay judges itself bad: " + clean("; ".join(map(str, two.get("problems") or [])))))
    elif two.get("health") == "warn":
        rows.append(("NOTE", "vdisplay judges itself warn: " + clean("; ".join(map(str, two.get("problems") or [])))))
    return rows


def capture(one, two):
    keys = ("capture_frames", "capture_lost", "capture_dropped", "capture_corrupted")
    if not all(isinstance(d, dict) and all(isinstance(d.get(k), int) for k in keys) for d in (one, two)):
        return "FAIL", "the capture counters could not be read"
    if one.get("run_id") != two.get("run_id"):
        return "FAIL", "camera-box restarted between the two reads: the capture was not measured"
    frames, lost, dropped, corrupted = (two[k] - one[k] for k in keys)
    text = f"{lost} of {frames} captured frames lost, {dropped} dropped, {corrupted} corrupted"
    if frames <= 0:
        return "FAIL", "the capture does not run: no new frame between the two reads"
    if dropped or corrupted or (lost > 1 and lost * 10000 > LOST_PER_10000 * frames):
        return "FAIL", text
    if lost:
        return "NOTE", text + ": one run does not tell this from the box without vdisplay; measure longer, with and without it"
    return "OK", text


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("declared")
    for x in ("--box", "--ports", "--source", "--sound", "--bandwidth", "--binary-sha", "--unit-sha", "--version"):
        d.add_argument(x, required=True)
    d.add_argument("--want-picture", action="store_true")
    sub.add_parser("undeclared").add_argument("--box", required=True)
    sub.add_parser("ports")
    c = sub.add_parser("capture")
    c.add_argument("first")
    c.add_argument("second")
    a = p.parse_args(argv)
    if a.cmd == "ports":
        print(",".join(sorted(screens(load(sys.stdin.read())))))
        return 0
    if a.cmd == "capture":
        both = []
        for path in (a.first, a.second):
            with open(path, encoding="utf-8") as f:
                both.append(load(f.read()))
        rows = [capture(*both)]
    else:
        got = parse(sys.stdin.read())
        rows = declared(got, a) if a.cmd == "declared" else undeclared(got, a.box)
    for state, text in rows:
        print(f"{state}|{text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
