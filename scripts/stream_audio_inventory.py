#!/usr/bin/env python3
"""issue 1421 -- READ-ONLY inventory of the stream OBS audio: every input with a level meter, its peak
over 10 s (the obs-websocket InputVolumeMeters event), its mute, its monitor type, and whether the program
scene tree reaches it (nested scenes and groups, enabled items only). It never changes OBS. Used by
scripts/foreign_audio_trace.py, which also runs when the E2E refuses a foreign program.

  stream_audio_inventory.py [<stream host>] [port]   (default: stream-snv's fleet address, issue 1584)
"""
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import obs_fleet_table  # noqa: E402
import obs_phase2 as op  # noqa: E402
import measurement_audio_meter_probe as mp  # noqa: E402

AUDIBLE_DBFS = -60.0


def tree(rpc, scenes, scene, seen=None):
    """The names of every enabled source the scene reaches, nested scenes and groups included."""
    seen = seen if seen is not None else set()
    if scene in seen:
        return set()
    seen.add(scene)
    out = set()
    for it in rpc("GetSceneItemList", {"sceneName": scene}).get("sceneItems", []):
        if not it.get("sceneItemEnabled", True):
            continue
        name = it.get("sourceName")
        out.add(name)
        if name in scenes:
            out |= tree(rpc, scenes, name, seen)
        if it.get("isGroup"):
            out |= {g.get("sourceName") for g in rpc("GetGroupSceneItemList", {"sceneName": name}).get("sceneItems", [])
                    if g.get("sceneItemEnabled", True)}
    return out


def peaks(host, port, seconds=10):
    """{input: the highest peak multiplier of the window}."""
    ws, out = mp._connect(host, port, "", 8), {}
    ws.settimeout(0.5)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            m = json.loads(ws.recv())
        except mp.WebSocketTimeoutException:
            continue
        d = m.get("d", {})
        if m.get("op") != 5 or d.get("eventType") != "InputVolumeMeters":
            continue
        for inp in d["eventData"].get("inputs", []):
            best = max((float(v) for ch in inp.get("inputLevelsMul", []) for v in ch), default=0.0)
            out[inp["inputName"]] = max(out.get(inp["inputName"], 0.0), best)
    return out


def read(host, port=4455):
    """{scene, special, inputs: [{name, peak_db, muted, in_program, monitor, kind, audible}]}, loudest first."""
    ws = op._conn(host, "")  # the rig OBS boxes run without auth

    def rpc(what, data):
        return op._rpc(ws, what, data, ignore_err=True)

    scene = rpc("GetCurrentProgramScene", {}).get("currentProgramSceneName")
    in_prog = tree(rpc, {s["sceneName"] for s in rpc("GetSceneList", {}).get("scenes", [])}, scene)
    # global audio devices (Desktop Audio / Mic) are always mixed
    special = {k: v for k, v in rpc("GetSpecialInputs", {}).items() if v and k != "requestId"}
    rows = []
    for name, peak in sorted(peaks(host, port).items(), key=lambda kv: -kv[1]):
        muted = rpc("GetInputMute", {"inputName": name}).get("inputMuted")
        db = 20 * math.log10(peak) if peak > 0 else -999.0
        inside = name in in_prog or name in special.values()
        rows.append({"name": name, "peak_db": db, "muted": muted, "in_program": inside,
                     "monitor": rpc("GetInputAudioMonitorType", {"inputName": name}).get("monitorType"),
                     "kind": rpc("GetInputSettings", {"inputName": name}).get("inputKind"),
                     "audible": inside and not muted and db > AUDIBLE_DBFS})
    return {"scene": scene, "special": special, "inputs": rows}


def lines(inv):
    out = [f"   program scene: {inv['scene']}", f"   global audio inputs: {inv['special']}",
           f"   {'input':34} {'peak dBFS':>9} {'muted':>6} {'in program':>10} {'monitor':>26} kind"]
    for r in inv["inputs"]:
        name = ("* " if r["audible"] else "") + r["name"]  # * = audible on the program right now
        out.append(f"   {name:34} {r['peak_db']:9.1f} {str(r['muted']):>6} {str(r['in_program']):>10} "
                   f"{str(r['monitor']):>26} {r['kind']}")
    return out


def main(argv):
    host = argv[0] if argv else obs_fleet_table.fleet_host("stream-snv")
    print("\n".join(lines(read(host, int(argv[1]) if len(argv) > 1 else 4455))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
