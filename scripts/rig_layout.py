#!/usr/bin/env python3
"""Issue 1569 -- the two rig layouts: the table, the planner and the validation behind rig-layout.sh.

A LAYOUT says which strih has which camera. It is a fixed value for each KEYS line of the two strih fact
files; the fact files stay the only source every consumer reads. SEPARATE is the table. JOINT is computed
from it (joint_of), so a port, a pin, a relay or a dev1 network exists once and a switch only MOVES it.

  * layout_of / differences / plan are pure: bytes in, bytes out. They touch only the VALUE of a declared
    line. Every other byte (comments, order, line ends) stays, so `separate` after `joint` is the same file.
  * problems_of judges what the repository's own tools say about a candidate: gather() runs the real fact
    loader and the real lookups on a temporary copy of the fact files.
  * apply_files replaces the files one by one and puts the old ones back when that fails partway.

scripts/bundle_state_video_nodes.py is generated from the fact files (scripts/video_nodes.py) and deployed
to the OBS boxes, so a switch rewrites it together with them.

Nothing here contacts a box or runs git. Not part of a layout: the cameras the E2E measures
(CAMERA_ACTIVE_SET in scripts/camera-set.sh), see .claude/rules/rig-layout.md.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path

SNV, PP = "strih-snv", "strih-pp"
NONE = "none"

# The facts a camera's strih decides. A layout fixes every one of them, on both boxes.
KEYS = ("STRIH_CAMERAS", "STRIH_CAMERA_DEV1_NET", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS",
        "STRIH_JXS_CAMERA_PIN_MS")

SEPARATE = {
    SNV: {
        "STRIH_CAMERAS": "2 3 5",
        "STRIH_CAMERA_DEV1_NET": "direct",
        "STRIH_BKSHADING_RELAYS": "3=sbc-relay@register:cam3-shading",
        "STRIH_JXS_CAMERAS": "2:7002 3:7003 5:7000",
        "STRIH_JXS_CAMERA_PIN_MS": "36",
    },
    PP: {
        "STRIH_CAMERAS": "1 4 6 7",
        "STRIH_CAMERA_DEV1_NET": "10.76.9",
        "STRIH_BKSHADING_RELAYS": "1=sbc-relay@register:cam1-shading 4=sbc-relay@register:cam4-shading "
                                  "6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771",
        "STRIH_JXS_CAMERAS": "1:7001 4:7004 6:7006 7:7007",
        "STRIH_JXS_CAMERA_PIN_MS": "36",
    },
}


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class LayoutError(Exception):
    """A refusal: nothing was changed (or everything was put back)."""


def _merged(*values: str) -> str:
    """The entries of several list facts as one list, in camera order (`N`, `N:PORT`, `N=RELAY`)."""
    entries = [e for v in values if v != NONE for e in v.split()]
    return " ".join(sorted(entries, key=lambda e: int(e.replace("=", ":").split(":")[0]))) or NONE


def joint_of(separate: dict) -> dict:
    """Every camera on strih-snv with the entries it has today; strih-pp has none. strih-snv's own pin and
    dev1 network stay. The moved cameras must already have the same pin: a switch never changes a pin."""
    snv, pp = separate[SNV], separate[PP]
    if snv["STRIH_JXS_CAMERA_PIN_MS"] != pp["STRIH_JXS_CAMERA_PIN_MS"]:
        raise LayoutError("the two boxes' STRIH_JXS_CAMERA_PIN_MS differ, so moving the cameras would change a pin")
    joined = dict(snv)
    for key in ("STRIH_CAMERAS", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS"):
        joined[key] = _merged(snv[key], pp[key])
    return {SNV: joined, PP: {key: NONE for key in KEYS}}


LAYOUTS = {"separate": SEPARATE, "joint": joint_of(SEPARATE)}


# --- pure: the fact lines -----------------------------------------------------------------------------

def fact_values(text: bytes, box: str) -> dict:
    """{key: value} of the KEYS lines of one fact file. A missing or repeated line is refused."""
    out = {}
    for line in text.split(b"\n"):
        key, sep, value = line.partition(b"=")
        name = key.decode("utf-8", "replace")
        if not sep or name not in KEYS:
            continue
        if name in out:
            raise LayoutError(f"{box}.env has {name} twice")
        out[name] = value.decode("utf-8", "backslashreplace")
    missing = [k for k in KEYS if k not in out]
    if missing:
        raise LayoutError(f"{box}.env has no {', '.join(missing)}")
    return out


def differences(texts: dict, layout: str) -> list:
    """What keeps the fact files ({box: bytes}) from being LAYOUT, one line per fact; [] = they are it."""
    out = []
    for box, facts in LAYOUTS[layout].items():
        have = fact_values(texts[box], box)
        out += [f"{box}.env {k} is '{have[k]}', not '{facts[k]}'" for k in KEYS if have[k] != facts[k]]
    return out


def layout_of(texts: dict):
    """The layout's name, or None when the fact files are neither."""
    return next((name for name in LAYOUTS if not differences(texts, name)), None)


def plan(texts: dict, target: str) -> dict:
    """{box: new bytes} of TARGET. Refuses fact files that are not exactly one of the layouts."""
    if layout_of(texts) is None:
        raise LayoutError("the fact files are neither layout")
    out = {}
    for box, facts in LAYOUTS[target].items():
        lines = texts[box].split(b"\n")
        for i, line in enumerate(lines):
            key = line.partition(b"=")[0].decode("utf-8", "replace")
            if b"=" in line and key in facts:
                lines[i] = f"{key}={facts[key]}".encode()
        out[box] = b"\n".join(lines)
    return out


# --- pure: the verdict over what the real tools printed ---------------------------------------------------

def expected_rows(layout: str) -> dict:
    """{camN: (box, port)} of a layout, from its STRIH_CAMERAS and STRIH_JXS_CAMERAS."""
    out = {}
    for box, facts in LAYOUTS[layout].items():
        ports = dict(e.split(":") for e in facts["STRIH_JXS_CAMERAS"].split() if e != NONE)
        for n in facts["STRIH_CAMERAS"].split():
            if n == NONE:
                continue
            if f"cam{n}" in out:
                raise LayoutError(f"layout {layout} lists cam{n} twice")
            out[f"cam{n}"] = (box, ports.get(n))
    return out


def problems_of(layout: str, rows: list) -> list:
    raise LayoutError("not implemented yet")


def gather(root: Path, boxes: Path, cams: list) -> list:
    raise LayoutError("not implemented yet")


def validated_nodes(root: Path, layout: str, texts: dict) -> bytes:
    raise LayoutError("not implemented yet")


def read_texts(root: Path) -> dict:
    return {box: (root / "scripts" / "strih-boxes" / f"{box}.env").read_bytes() for box in (SNV, PP)}


def _known_layout(texts: dict) -> str:
    name = layout_of(texts)
    if name is None:
        raise LayoutError("neither layout:\n" + "\n".join(
            f"  not {n}: {d}" for n in LAYOUTS for d in differences(texts, n)))
    return name


def check(root: Path, texts: dict) -> str:
    raise LayoutError("not implemented yet")


def set_layout(root: Path, target: str) -> str:
    raise LayoutError("not implemented yet")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rig-layout.sh", description="Show, check or switch the rig layout in the "
                                 "repository (issue 1569). No box is contacted and nothing is committed.")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                    help="the repository root to work on (default: the one this script is in)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="name the layout, or say it's neither (exit 1)")
    sub.add_parser("check", help="show, plus the real fact loader, every lookup and the generated node list")
    sub.add_parser("set", help="switch the layout").add_argument("layout", choices=sorted(LAYOUTS))
    args = ap.parse_args(argv)
    root = args.root.resolve()

    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    for sig in _STOP_SIGNALS:
        signal.signal(sig, stop)  # through apply_files' undo
    try:
        if args.cmd == "show":
            print(_known_layout(read_texts(root)))
        elif args.cmd == "check":
            print(f"{check(root, read_texts(root))}: OK")
        else:
            print(set_layout(root, args.layout))
    except (LayoutError, OSError, subprocess.TimeoutExpired) as e:
        print(f"rig-layout: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
