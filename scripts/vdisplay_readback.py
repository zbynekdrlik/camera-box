#!/usr/bin/env python3
"""issue 1598: grade vstack's vdisplay after an install, from its own API (vdisplay-config's Status/Sources).

Two subcommands, run by scripts/lib/vdisplay-install.sh (vdisplay_readback) on dev1:

  wait PREV NOW --key K --source S [--sound no]
      exit 0 (and prints why) once screen K shows the NDI source S with BOTH its picture
      (totals.video_presented) and its sound (totals.audio_frames) moving between the two reads AND its
      health window is full (the status judges rates over that window only); else exit 3 + the reason.
      --sound no: a screen whose sound is declared off (the picture alone).
  report STATUS SOURCES --key K --source S --pcm P --version V --box B --flowing yes|"no: why"
      prints the status (health, problems, the source, the picture and sound counters, the window rates,
      the A/V offset) and vdisplay's own listing of the PCM and the connector; exit 0 when it reads ok or
      warn (WARNING lines), 1 when anything is wrong (FAIL lines). P = `off` (the sound is declared off) or
      `auto` (on, its PCM resolved at the install and not known here).

Pure functions (flowing, report) take parsed dicts and are unit-tested in
tests/python/test_vdisplay_install_1598.py.
"""
import argparse
import json
import sys

WAITING = 3


def _screen(status, key):
    return ((status or {}).get("screens") or {}).get(key)


def flowing(prev, now, key, source, sound=True):
    """(True, why) once screen KEY shows SOURCE and its picture (and, with SOUND, its sound) counters moved."""
    if (now or {}).get("state") == "off":
        return True, "vdisplay is switched off by its own on/off: no picture is expected"
    s1 = _screen(now, key)
    if not s1:
        return False, f"no screen {key} in vdisplay's status yet"
    name = s1.get("ndi_source_name")
    if name != source:
        return False, f"screen {key} is connected to {name!r}, not {source!r} (the NDI find window is up to 10 s)"
    t0 = (_screen(prev, key) or {}).get("totals") or {}
    t1 = s1.get("totals") or {}
    for field, what in (("video_presented", "picture"), ("audio_frames", "sound"))[:2 if sound else 1]:
        if int(t1.get(field, 0)) <= int(t0.get(field, 0)):
            return False, f"no new {what} on screen {key} ({field} {t0.get(field, 0)} -> {t1.get(field, 0)})"
    if s1.get("window") is None:
        return False, f"screen {key} flows; its health window is not full yet"
    return True, f"screen {key} shows {source!r}: {'picture and sound move' if sound else 'the picture moves, its sound is off'}, health window full"


def picked_source(doc, key):
    """The NDI source of screen KEY in a vdisplay config, or in the config a status carries; "" for none."""
    for part in ("config", "screens", key, "video", "ndi_source"):
        if not isinstance(doc, dict):
            return ""
        if part != "config" or "config" in doc:
            doc = doc.get(part)
    return doc if isinstance(doc, str) and doc.isprintable() else ""


def _num(v, fmt="{:.1f}"):
    return "-" if v is None else fmt.format(v)


def report(status, sources, key, source, pcm, version, box, flowing_note):
    """(lines, rc): the operator lines and 0 (ok / warn) or 1 (anything wrong)."""
    out, fails, warns = [], [], []
    status = status or {}
    s = _screen(status, key) or {}
    cfg_screen = (((status.get("config") or {}).get("screens")) or {}).get(key) or {}
    t = s.get("totals") or {}
    w = s.get("window") or {}
    wr = w.get("rates") or {}
    out.append(f"READBACK vdisplay {status.get('version', '?')} on {box} (run {status.get('run_id', '?')}): "
               f"health {status.get('health', '?')}")
    out.append(f"  screen {key}: health {s.get('health', '?')}, output {s.get('output') or 'none'} "
               f"({s.get('output_format') or '-'}), NDI {s.get('ndi_source_name')!r} "
               f"({s.get('ndi_color') or '-'}, {s.get('ndi_bandwidth') or '-'})")
    out.append(f"  picture: received {t.get('video_received', '-')}, presented {t.get('video_presented', '-')}, "
               f"dropped {t.get('video_dropped', '-')}; window {_num(w.get('secs'))} s: "
               f"{_num(wr.get('video_received_fps'))} fps in, {_num(wr.get('video_presented_fps'))} shown, "
               f"{_num(wr.get('video_dropped_ps'), '{:.2f}')} dropped/s")
    out.append(f"  sound: frames {t.get('audio_frames', '-')}, underruns {t.get('audio_underruns', '-')}; "
               f"window {_num(wr.get('audio_underruns_ps'), '{:.2f}')} underruns/s, "
               f"A/V {_num(w.get('av_offset_ms', s.get('av_offset_ms')))} ms, "
               f"sound delay {_num(s.get('sound_delay_ms'))} ms, picture delay {_num(s.get('picture_delay_ms'))} ms "
               f"(hold {_num(s.get('picture_hold_ms'))} ms)")
    out.append(f"  process: cpu {_num(status.get('cpu_pct'))} %, cores {status.get('cpus')}, "
               f"config_error {status.get('config_error')}, console_error {status.get('console_error')}, "
               f"cpus_error {status.get('cpus_error')}")
    problems = list(status.get("problems") or [])
    out.append("  problems: " + ("; ".join(problems) if problems else "none"))

    if not status:
        fails.append("no status was read from vdisplay")
    if status and status.get("version") != version:
        fails.append(f"vdisplay reports version {status.get('version')!r}, the pin installs {version!r}")
    if status.get("config_error"):
        fails.append(f"vdisplay refused its config file: {status.get('config_error')}")
    if status.get("state") == "off":  # issue 1602: on purpose, so only the program itself is graded
        warns.append("vdisplay is switched off by its own on/off: no picture and no sound are expected")
        return _result(out, fails, warns)
    if status and not s:
        fails.append(f"vdisplay has no screen {key}")
    if s:
        got_audio = cfg_screen.get("audio") or {}
        if ((cfg_screen.get("video") or {}).get("ndi_source") != source
                or (got_audio.get("source") == "off") != (pcm == "off")
                or (pcm not in ("off", "auto") and got_audio.get("pcm") != pcm)):
            fails.append(f"vdisplay runs another config for {key} (ndi_source "
                         f"{(cfg_screen.get('video') or {}).get('ndi_source')!r}, sound "
                         f"{got_audio.get('source')!r}, pcm {got_audio.get('pcm')!r}); declared: {source!r}, sound {pcm}")
        if s.get("ndi_source_name") != source:
            fails.append(f"screen {key} is not connected to {source!r} (now {s.get('ndi_source_name')!r})")
    if flowing_note != "yes":
        fails.append(f"{'the picture did not flow' if pcm == 'off' else 'the picture and the sound did not both flow'}: {flowing_note.removeprefix('no: ')}")
    worst = "bad" if "bad" in (status.get("health"), s.get("health")) else (
        "warn" if "warn" in (status.get("health"), s.get("health")) else "ok")
    if worst == "bad":
        fails.append("vdisplay judges itself bad (problems above)")
    elif worst == "warn":
        warns.append("vdisplay judges itself warn (problems above): it shows and plays, something is off")

    if sources:
        pcms = list(sources.get("pcms") or [])
        connectors = {c.get("name"): (card.get("path"), c.get("connected"))
                      for card in (sources.get("cards") or []) for c in (card.get("connectors") or [])}
        named = pcm not in ("off", "auto")
        out.append(f"  sources: pcm {pcm}{'' if not named else ' listed' if pcm in pcms else ' NOT listed'} by vdisplay; connector "
                   f"{key} {('on %s (connected %s)' % connectors[key]) if key in connectors else 'NOT listed'}; "
                   f"errors {sources.get('errors') or 'none'}")
        if named and pcm not in pcms:
            fails.append(f"vdisplay's own ALSA listing has no {pcm} (it lists: {', '.join(pcms) or 'nothing'})")
        if key not in connectors:
            fails.append(f"vdisplay's own DRM listing has no connector {key}")
    else:
        warns.append("vdisplay's /api/sources was not read: the PCM and connector listing is unchecked")

    return _result(out, fails, warns)


def _result(out, fails, warns):
    """(lines, rc): OUT with the FAIL and WARNING lines and the result line."""
    out += [f"FAIL: [issue 1598] {f}" for f in fails]
    out += [f"WARNING: [issue 1598] {w}" for w in warns]
    if fails:
        out.append(f"RESULT-READBACK: FAIL ({len(fails)})")
        return out, 1
    out.append("RESULT-READBACK: " + ("ok" if not warns else f"ok with {len(warns)} warning(s)"))
    return out, 0


def _load(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return json.loads(text) if text.strip() else {}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pw = sub.add_parser("wait")
    pw.add_argument("prev")
    pw.add_argument("now")
    pw.add_argument("--key", required=True)
    pw.add_argument("--source", required=True)
    pw.add_argument("--sound", choices=("yes", "no"), default="yes")
    pr = sub.add_parser("report")
    pr.add_argument("status")
    pr.add_argument("sources")
    for a in ("--key", "--source", "--pcm", "--version", "--box", "--flowing"):
        pr.add_argument(a, required=True)
    ps = sub.add_parser("source")
    ps.add_argument("file")
    ps.add_argument("--key", required=True)
    a = p.parse_args(argv)
    if a.cmd == "source":
        try:
            doc = _load(a.file)
        except ValueError:  # vdisplay refuses that file too: no source to keep
            doc = {}
        print(picked_source(doc, a.key))
        return 0
    if a.cmd == "wait":
        ok, why = flowing(_load(a.prev), _load(a.now), a.key, a.source, a.sound == "yes")
        print(why)
        return 0 if ok else WAITING
    lines, rc = report(_load(a.status), _load(a.sources), a.key, a.source, a.pcm, a.version, a.box, a.flowing)
    print("\n".join(lines))
    return rc


if __name__ == "__main__":
    sys.exit(main())
