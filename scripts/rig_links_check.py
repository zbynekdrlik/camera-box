#!/usr/bin/env python3
"""Issue 1563 -- the rig check of a venue without a painter (Poprad): PASS or FAIL for its links, sound, versions, load.

    scripts/rig_links_check.py --venue pp [--minutes 10] [--drive] [--out result.json]

Reads every box twice over HTTP, at the two ends of the window, and grades the difference: never a loop, never ssh.
`--drive` starts the stream (into restreamer's local ingest) and the recording for the window and stops them after it;
it refuses while either runs. Run it only off air, with the rig lease and no event active in restreamer. Without it the
stream PC has to stream and record by itself, else the verdict is FAIL "no load".

PASS needs all of it: no damaged picture on any link (concealed, undecodable, repeated), no lost sound sample, at most
one lost captured frame per camera and minute, every link running at 30 pictures a second, every resend on with a reserve
of at least one picture on the program link, every app on its pin, the load on at both ends. Data recovered in time is
a note. What could not be read is a FAIL by name. It does not see the picture's content, the sound against the picture,
or the YouTube recording.

Exit: 0 PASS, 1 FAIL, 2 usage or refused.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FPS = 30
MIN_FRAMES = 0.98          # of the expected pictures over the window (two reads are never exactly the window apart)
CAPTURE_LOST_PER_MIN = 1   # a camera's single repeated frame is a note, more is a fault
PROGRAM_HOLD_MIN_MS = 34   # one program picture: scripts/lib/strih-box-jxs-resend-facts.sh refuses less
DAMAGE = (("jxs_concealed", "damaged pictures"), ("jxs_undecodable", "unreadable pictures"))
SOUND = (("rx_loss", "samples lost"), ("rx_gaps", "gaps"), ("underruns", "underruns"))
CAPTURE = (("capture_dropped", "captured frames dropped"), ("capture_corrupted", "damaged captured frames"))


def _delta(a, b, key):
    """b - a of one counter; None when either read does not carry the number."""
    x, y = (a or {}).get(key), (b or {}).get(key)
    return y - x if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None


def _by_name(snap, side):
    return {c.get("sink_input"): c for c in (snap.get(side) or {}).get("connections", [])}


def _link(label, a, b, minutes, program, fails, notes):
    if not a or not b:
        fails.append(f"{label}: not read")
        return
    frames = _delta(a, b, "jxs_frames")
    if frames is None:
        fails.append(f"{label}: jxs_frames not published")
        return
    if frames < 0 or a.get("counters_since") != b.get("counters_since"):
        fails.append(f"{label}: restarted inside the window, its losses are not known")
        return
    if frames < MIN_FRAMES * FPS * 60 * minutes:
        fails.append(f"{label}: {frames} frames in {minutes} min, {int(FPS * 60 * minutes)} expected")
    for key, what in DAMAGE:
        d = _delta(a, b, key)
        if d is None:
            fails.append(f"{label}: {key} not published")
        elif d:
            fails.append(f"{label}: {d} {what}")
    hold = b.get("resend_hold_ms")
    if not isinstance(hold, (int, float)):
        fails.append(f"{label}: resend_hold_ms not published")
    elif hold <= 0:
        fails.append(f"{label}: the resend is off")
    elif program and hold < PROGRAM_HOLD_MIN_MS:
        fails.append(f"{label}: resend reserve {hold:g} ms, under one picture ({PROGRAM_HOLD_MIN_MS} ms): resends come too late")
    asked = _delta(a, b, "jxs_asked_datagrams") or 0
    if asked:
        notes.append(f"{label}: {asked} datagrams asked again, {_delta(a, b, 'jxs_recovered')} recovered, "
                     f"{_delta(a, b, 'jxs_too_late')} slices too late")


def _sound(side, a, b, fails):
    if not a or not b:
        fails.append(f"{side} sound: not read")
        return
    packets = _delta(a, b, "rx_packets")
    if packets is None or packets <= 0:
        fails.append(f"{side} sound: no packet in the window")
    if a.get("counters_since") != b.get("counters_since"):
        fails.append(f"{side} sound: restarted inside the window, its losses are not known")
        return
    for key, what in SOUND:
        d = _delta(a, b, key)
        if d is None:
            fails.append(f"{side} sound: {key} not published")
        elif d:
            fails.append(f"{side} sound: {d} {what}")


def _versions(label, got, pins, want, fails):
    for app in want:
        v, pin = (got or {}).get(app), pins.get(app)
        if not v:
            fails.append(f"{label} {app}: version not read")
        elif pin and v.lstrip("v").split("+")[0] != pin.lstrip("v"):
            fails.append(f"{label} {app} {v}, pinned {pin}")


def grade(a, b, minutes, pin, cameras):
    """The verdict of the two reads: {"pass", "fails", "notes"}. Pure."""
    fails, notes = [], []
    for end, snap in (("start", a), ("end", b)):
        load = snap.get("load") or {}
        off = [k for k in ("streaming", "recording") if load.get(k) is not True]
        if off:
            fails.append(f"no load at the {end} of the window: {' and '.join(off)} off or not read")
    sa, sb, ta, tb = (_by_name(s, side) for side in ("strih", "stream") for s in (a, b))
    for cam in cameras:
        n = f"JXS {cam} src"
        _link(n, sa.get(n), sb.get(n), minutes, False, fails, notes)
        x, y = (a.get("cams") or {}).get(cam), (b.get("cams") or {}).get(cam)
        if not x or not y:
            fails.append(f"{cam}: not read")
            continue
        if x.get("counters_since") != y.get("counters_since"):
            fails.append(f"{cam}: restarted inside the window, its losses are not known")
        else:
            for key, what in CAPTURE:
                d = _delta(x, y, key)
                if d is None or d:
                    fails.append(f"{cam}: {key} not published" if d is None else f"{cam}: {d} {what}")
            lost = _delta(x, y, "capture_lost")
            if lost is None:
                fails.append(f"{cam}: capture_lost not published")
            elif lost:
                (fails if lost > CAPTURE_LOST_PER_MIN * minutes else notes).append(f"{cam}: {lost} captured frames lost")
        _versions(cam, y.get("versions"), pin, ("camera-box", "intercom-cambox", "dsync"), fails)
    _link("JXS PGM src", ta.get("JXS PGM src"), tb.get("JXS PGM src"), minutes, True, fails, notes)
    _sound("strih", sa.get("dante-input"), sb.get("dante-input"), fails)
    _sound("stream", ta.get("dante-input"), tb.get("dante-input"), fails)
    for side in ("strih", "stream"):
        want = ("obs", "dsync") + (("intercom-hub",) if side == "strih" and "intercom-hub" in pin else ())
        _versions(side, (b.get(side) or {}).get("versions"), pin, want, fails)
    return {"pass": not fails, "fails": fails, "notes": notes}


def _pin(path, key):
    m = re.search(rf"^{key}=(\S+)", (HERE / path).read_text(), re.MULTILINE)
    if not m:
        raise SystemExit(f"rig-links-check: {path} names no {key}")
    return m.group(1)


def pins():
    """The pinned version of every app the check grades, from the pin files."""
    gate = (HERE / "dantesync-version-gate.sh").read_text()
    return {"obs": _pin("obs-release.pin", "OBS_RELEASE_TAG"),
            "dsync": re.search(r"DANTESYNC_VERSION_PIN:-([0-9.]+)\}", gate).group(1),
            "camera-box": _pin("capture-release.pin", "CAPTURE_RELEASE_TAG"),
            "intercom-cambox": _pin("cambox-intercom-release.pin", "INTERCOM_CAMBOX_RELEASE_TAG"),
            "intercom-hub": _pin("intercom-release.pin", "INTERCOM_RELEASE_TAG")}


def venue(name):
    """The boxes of a venue from the box facts: {"strih", "stream" = host to dial, "cameras", "camera_net"}."""
    v = {}
    for f in sorted((HERE / "strih-boxes").glob("*.env")):
        facts = dict(re.findall(r"^([A-Z0-9_]+)=(.*)$", f.read_text(), re.MULTILINE))
        if facts.get("STRIH_VENUE") != name:
            continue
        # dev1 reaches Poprad's boxes by name through the venue's router, SNV's on their own address
        v[facts["STRIH_ROLE"]] = f"{f.stem}.remote.lan" if name == "pp" else facts["STRIH_IP"]
        if facts["STRIH_ROLE"] == "strih":
            v["cameras"] = [f"cam{n}" for n in facts["STRIH_CAMERAS"].split() if n.isdigit()]
            v["camera_net"] = facts["STRIH_CAMERA_DEV1_NET"]
    if not {"strih", "stream", "cameras"} <= set(v):
        raise SystemExit(f"rig-links-check: the box facts declare no whole venue '{name}'")
    if v["camera_net"] in ("", "none"):
        v["camera_net"] = "10.77.9"
    return v


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read())
    except (OSError, ValueError) as e:
        print(f"  could not read {url}: {e}", file=sys.stderr)
        return {}


def _services(host):
    return {s.get("id"): s.get("version") for s in _get(f"http://{host}:8893/api/status").get("services", [])}


def snapshot(v, load):
    s = {"load": load, "cams": {}}
    for side in ("strih", "stream"):
        s[side] = {"connections": _get(f"http://{v[side]}:8899/video-connections.json").get("connections", []),
                   "versions": _services(v[side])}
    for cam in v["cameras"]:
        host = f"{v['camera_net']}.{60 + int(cam[3:])}"
        d = _get(f"http://{host}:8896/video.json")
        if d:
            since = next((c.get("counters_since") for c in d.get("connections", []) if c.get("kind") == "jxs"), None)
            s["cams"][cam] = dict({k: d.get(k) for k in ("capture_frames", "capture_lost", "capture_dropped", "capture_corrupted")},
                                  counters_since=since, versions=_services(host))
    return s


class Obs:
    """The stream PC's OBS: is it streaming and recording, and the switch for --drive."""

    def __init__(self, host):
        sys.path.insert(0, str(HERE))
        import obs_phase2
        self.o, self.ws = obs_phase2, obs_phase2._conn(host)

    def call(self, request):
        r = self.o._rpc(self.ws, request)
        return r.get("responseData", r)

    def load(self):
        return {"streaming": bool(self.call("GetStreamStatus").get("outputActive")),
                "recording": bool(self.call("GetRecordStatus").get("outputActive"))}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--venue", required=True, choices=("pp", "snv"))
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--drive", action="store_true", help="start and stop the stream and the recording (off air only)")
    p.add_argument("--out", help="write the result JSON here")
    a = p.parse_args(argv)
    v, pin = venue(a.venue), pins()
    obs = Obs(v["stream"])
    started = []
    if a.drive and any(obs.load().values()):
        print("rig-links-check: refused, the stream PC is already streaming or recording", file=sys.stderr)
        return 2
    try:
        if a.drive:
            for out in ("Stream", "Record"):
                obs.call(f"Start{out}")
                started.append(out)
                time.sleep(3)
            time.sleep(10)
        first = snapshot(v, obs.load())
        t0 = time.monotonic()
        time.sleep(a.minutes * 60)
        last = snapshot(v, Obs(v["stream"]).load())
        took = (time.monotonic() - t0) / 60
    finally:
        for out in reversed(started):
            try:
                Obs(v["stream"]).call(f"Stop{out}")
            except Exception as e:  # noqa: BLE001 - the other output still has to be stopped
                print(f"rig-links-check: Stop{out} failed: {e}", file=sys.stderr)
    r = grade(first, last, round(min(took, a.minutes + 1), 2), pin, v["cameras"])
    r.update(venue=a.venue, minutes=a.minutes, at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), start=first, end=last)
    if a.out:
        Path(a.out).write_text(json.dumps(r, indent=1))
    for n in r["notes"]:
        print(f"  note  {n}")
    for f in r["fails"]:
        print(f"  FAIL  {f}")
    print(f"RIG CHECK {a.venue}: {'PASS' if r['pass'] else 'FAIL'} ({a.minutes:g} min, {len(v['cameras'])} cameras, stream + recording)")
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
