#!/usr/bin/env python3
"""Issue 1553 -- one command that names the hop a FOREIGN sound enters the stream program at (about 12 s).

The known path: sources -> mbc (the FOH mixing PC) -> Dante -> the stream OBS input `mbc` -> program. Read-only:
the program-audio sampler (scripts/program_audio_sampler.py, :8891: its verdict, the graphics PC's sound compared
with the program, fohmixer's proof of the open mbc channels) and the stream OBS inputs with their meters.

  foreign_audio_trace.py [<stream host>] [--sampler URL]     exit 0 = nothing foreign now, 1 = a hop is named,
                                                             2 = a needed reading is missing
"""
import argparse
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import obs_fleet_table  # noqa: E402
import stream_audio_inventory as inventory  # noqa: E402

PROGRAM_INPUT = "mbc"
SAMPLER_FRESH_S = 15
OPEN_RE = re.compile(r"not hand1 sync only(?: \(open (.*?)\))?(?:, program tree|\)$)")


def judge(sampler, inv):
    """(exit code, [lines]) from the sampler's JSON and the inventory; either may be None = not read."""
    out, unread = [], []
    if inv is None:
        unread.append("the stream OBS inputs could not be read")
    else:
        for r in inv["inputs"]:
            if r["audible"] and r["name"] != PROGRAM_INPUT:
                out.append(f"stream OBS: input '{r['name']}' is audible in the program ({r['peak_db']:.1f} dBFS): mute it there")
    if sampler is None or (sampler.get("age_s") or 0) > SAMPLER_FRESH_S:
        return (1 if out else 2), out + ["the program sound guard gives no fresh reading"] + unread
    cg = sampler.get("cg") or {}
    for s in cg.get("sources") or []:
        if s.get("in_program") == "PRESENT":
            out.append(f"graphics PC: {s['name']} ({s.get('level_dbfs')} dBFS) is heard in the program")
    text = (cg.get("advisory") or {}).get("text") or ""
    opened = OPEN_RE.search(text)
    foreign = sampler.get("verdict") == "FOREIGN"
    if opened:
        out.append("mbc: channels besides the measurement one are open to the stream: "
                   + (opened.group(1) or "not named") + " (fohmixer closes them)")
    if foreign and not out:
        if "mbc proof: hand1 sync only" in text:
            out.append("mbc: only the measurement channel is open, so the sound comes in on that channel itself: "
                       "its cable, the cam2 sound card, or the measurement sound is damaged")
        else:
            out.append(f"mbc: stream OBS plays nothing else, so it comes from mbc; its open channels are not known ({text or 'no proof'})")
    if out:
        return 1, out + unread
    if unread:
        return 2, unread
    if sampler.get("verdict") not in ("MEASUREMENT", "SILENT"):
        return 2, [f"the program sound guard reads {sampler.get('verdict')}: {sampler.get('reason') or 'no reason given'}"]
    return 0, ["nothing foreign in the stream program now (the last one was heard at "
               f"{sampler.get('last_foreign_ts_utc') or 'no time since the guard started'})"]


def _sampler(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return json.load(r)
    except (OSError, ValueError) as e:
        print(f"   sampler not read: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def _inventory(host):
    try:
        return inventory.read(host)
    except (Exception, SystemExit) as e:  # obs_phase2 exits on a refused connection; a missing read is named, never "clean"
        print(f"   stream OBS not read: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("host", nargs="?", default="")
    ap.add_argument("--sampler", default="")
    a = ap.parse_args(argv)
    host = a.host or obs_fleet_table.fleet_host("stream-snv")
    sampler = _sampler(a.sampler or f"http://{obs_fleet_table.fleet_host('stream-snv')}:8891/program-audio.json")
    inv = _inventory(host)
    if sampler:
        print(f"   guard: {sampler.get('verdict')}, {sampler.get('rms_dbfs')} dBFS, "
              f"{sampler.get('outside_band_pct')} % outside the measurement band {sampler.get('reason') or ''}")
        print(f"   mbc: {((sampler.get('cg') or {}).get('advisory') or {}).get('text')}")
    if inv:
        print("\n".join(inventory.lines(inv)))
    rc, found = judge(sampler, inv)
    for line in found:
        print(f"=> {line}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
