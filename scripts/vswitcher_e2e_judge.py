#!/usr/bin/env python3
"""issue 1656: the judge of the release test with vswitcher cutting (scripts/vswitcher-e2e.sh).

  vswitcher_e2e_judge.py [--youtube] DIR PHONES SECS CAM [CAM ...]    rc 0 = PASS; writes the block `vswitcher` into DIR/verdict.json
DIR holds verdict.json (both recordings, picture and sound) and vswitcher's own pages before and after the window:
cameras-0/1.json and sound-0/1.json, and e2e-load.txt with a line per phone of the load. The phones are the load, not the
measured way: they must have watched all of the SECS seconds (25 of 30 pictures a second, no reconnect). A missing or unreadable part is a failure, never a pass.
--youtube: the run went to YouTube, so the verdict must have that block too.
"""
import json
import os
import sys

CAMERA_FAULTS = ("damaged", "lost", "repeated", "dropped", "offClock", "tooLate")
SOUND_FAULTS = ("lost", "gaps", "underruns")
# blocks of the verdict that must be there and pass, next to its own overall_pass
BLOCKS = (("program_audio_tones", "the tones from cam2 to the stream's recording"), ("dante_loss", "the lost blocks on mbc and FOH"))


def _load(d, name):
    try:
        with open(os.path.join(d, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _rose(before, after, faults, flow, who):
    """What went wrong between two reads of one input, as sentences."""
    try:
        if after[flow] <= before[flow]:
            return ["%s: %s did not grow" % (who, flow)]
        return ["%s: %s +%d" % (who, k, after[k] - before[k]) for k in faults if after[k] != before[k]]
    except (KeyError, TypeError):
        return ["%s: its counts cannot be read" % who]


def _phones(d, want, secs):
    try:
        with open(os.path.join(d, "e2e-load.txt")) as f:
            rows = [dict(p.split("=", 1) for p in x.split() if "=" in p) for x in f if x.startswith("phone=")]
    except OSError:
        rows = []
    if len(rows) != want:
        return ["the load: %d of %d phones reported" % (len(rows), want)]
    why = []
    for r in rows:
        try:
            pictures, again = int(r["pictures"]), int(r["reconnects"])
        except (KeyError, ValueError):
            why.append("the load: phone %s: its counts cannot be read" % r["phone"])
            continue
        if pictures < 25 * secs or again:
            why.append("the load: phone %s: %d pictures in at least %d s, %d reconnects" % (r["phone"], pictures, secs, again))
    return why


def judge(d, phones, secs, cameras, youtube=False):
    why = []
    verdict = _load(d, "verdict.json")
    if not isinstance(verdict, dict):
        return ["there is no verdict of the recordings"]
    if verdict.get("overall_pass") is not True:
        why.append("the recordings did not pass (overall_pass)")
    for key, what in BLOCKS + ((("youtube_leg", "the video on YouTube"),) if youtube else ()):
        if (verdict.get(key) or {}).get("pass") is not True:
            why.append("%s: %s" % (what, (verdict.get(key) or {}).get("verdict", "not measured")))
    reads = [{c.get("camera"): c for c in _load(d, "cameras-%d.json" % n) or []} for n in (0, 1)]
    for cam in cameras:
        why += _rose(reads[0].get(cam), reads[1].get(cam), CAMERA_FAULTS, "received", cam)
    why += _rose(_load(d, "sound-0.json"), _load(d, "sound-1.json"), SOUND_FAULTS, "packets", "sound")
    why += _phones(d, phones, secs)
    return why


def main(argv):
    youtube = argv[:1] == ["--youtube"]
    argv = argv[1:] if youtube else argv
    if len(argv) < 4:
        print(__doc__, file=sys.stderr)
        return 2
    d, cameras = argv[0], argv[3:]
    why = judge(d, int(argv[1]), int(argv[2]), cameras, youtube)
    path = os.path.join(d, "verdict.json")
    doc = _load(d, "verdict.json")
    doc = doc if isinstance(doc, dict) else {}
    doc["vswitcher"] = {"pass": not why, "reasons": why}
    doc["overall_pass"] = not why
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f, indent=1)
    os.replace(path + ".tmp", path)
    for w in why:
        print("  FAIL " + w)
    print("VERDICT: " + ("FAIL" if why else "PASS"))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
