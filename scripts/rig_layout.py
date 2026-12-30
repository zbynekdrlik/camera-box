#!/usr/bin/env python3
"""Issue 1569 -- the two rig layouts: the table, the planner and the validation behind rig-layout.sh.

A LAYOUT says which strih has which camera. It is a fixed value for each KEYS line of the two strih fact
files, plus (issue 1553) the program audio offsets that follow those cameras (AUDIO_KEY on both strih boxes
and on stream-pp); the fact files stay the only source every consumer reads. SEPARATE is the table. JOINT is
computed from it (joint_of), so a port, a pin, a relay or a dev1 network exists once and a switch only MOVES it.

  * layout_of / differences / plan are pure: bytes in, bytes out. They touch only the VALUE of a declared
    line. Every other byte (comments, order, line ends) stays, so `separate` after `joint` is the same file.
  * problems_of judges what the repository's own tools say about a candidate: gather() runs the real fact
    loader and the real lookups on a temporary copy of the fact files.
  * apply_files replaces the files one by one and puts the old ones back when that fails partway.

scripts/bundle_state_video_nodes.py is generated from the fact files (scripts/video_nodes.py) and deployed
to the OBS boxes, so a switch rewrites it together with them.

Nothing here contacts a box or runs git. The cameras the E2E measures by default follow the layout through
the fact files: CAMERA_ACTIVE_SET defaults to strih-snv's STRIH_CAMERAS (scripts/camera-set.sh,
scripts/camera_active_default.py), see .claude/rules/rig-layout.md.
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

SNV, PP, STREAM_PP, STREAM_SNV = "strih-snv", "strih-pp", "stream-pp", "stream-snv"
NONE = "none"

# The facts a camera's strih decides. A layout fixes every one of them, on both boxes.
KEYS = ("STRIH_CAMERAS", "STRIH_CAMERA_DEV1_NET", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS",
        "STRIH_JXS_CAMERA_PIN_MS", "STRIH_JXS_CAMERA_MAX_BPP", "STRIH_JXS_CAMERA_RESEND")

# Issue 1553 (owner ROZHODNUTE 9.12.2026, issue 1553 comment 7553152348): a strih camera's one more frame of
# fixed reserve (the pin 36 -> 70, pin_for_frames(3, 2, 33.3 ms), a 133.3 ms grid age) is aligned by moving
# the AUDIO by the same 34 ms, never by shrinking a resend reserve: the strih's own program audio (its recording
# and NDI outputs) and its venue stream box's program audio. So the offsets follow the cameras: a strih with
# cameras declares 34, a strih without them none, and stream-pp's offset carries the 34 only while strih-pp has
# its cameras. stream-snv's 147 is the same in both layouts (strih-snv has cameras in both) and is no layout fact.
AUDIO_KEY = "STRIH_PROGRAM_AUDIO_SYNC_MS"
CAMERA_RESERVE_AUDIO_MS = 34

# The joint rig's program sound goes through dsg and reaches stream-snv later than the SNV mix: at the Poprad
# concert of 12.12.2026 the A/V verifier read it 120 ms late on air (7 clips in 20 min, 893 ms picture pin).
# Owner 12.12.2026: the PICTURE waits ("zvuk musis mat oneskoreny kvoli samples resend"), never the audio
# offset. Whole frames keep the pin's phase: four at 30 fps = 133 ms, 13 ms from the measured 120.
PIN_KEY = "STRIH_JXS_PROGRAM_PIN_MS"
JOINT_PROGRAM_PIN_ADD_MS = 133

SEPARATE = {
    SNV: {
        "STRIH_CAMERAS": "2 3 5",
        "STRIH_CAMERA_DEV1_NET": "direct",
        "STRIH_BKSHADING_RELAYS": "3=sbc-relay@register:cam3-shading",
        "STRIH_JXS_CAMERAS": "2:7002 3:7003 5:7000",
        "STRIH_JXS_CAMERA_PIN_MS": "70",
        # issue 1589 (owner 13.12.2026): no receiver cap on the separate rig, like strih-pp; the sender's
        # automatic (vstack jxs_auto_bpp) steps each camera by itself. The 4 is the joint rig's (joint_of).
        "STRIH_JXS_CAMERA_MAX_BPP": "0",
        # issue 1553 (vstack#64): the camera link resends, its reserve derived from the pin (70 -> 27 ms)
        "STRIH_JXS_CAMERA_RESEND": "on",
        AUDIO_KEY: str(CAMERA_RESERVE_AUDIO_MS),
    },
    PP: {
        "STRIH_CAMERAS": "1 4 6 7",
        "STRIH_CAMERA_DEV1_NET": "10.76.9",
        "STRIH_BKSHADING_RELAYS": "1=sbc-relay@register:cam1-shading 4=sbc-relay@register:cam4-shading "
                                  "6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771",
        "STRIH_JXS_CAMERAS": "1:7001 4:7004 6:7006 7:7007",
        # issue 1553: the same one-frame reserve as strih-snv (one PP/SNV design)
        "STRIH_JXS_CAMERA_PIN_MS": "70",
        "STRIH_JXS_CAMERA_MAX_BPP": "0",
        "STRIH_JXS_CAMERA_RESEND": "on",
        AUDIO_KEY: str(CAMERA_RESERVE_AUDIO_MS),
    },
    # stream-pp: 340 (180 measured with the 3 ms program pin + 160 for its pin 163 = the 70 ms resend reserve, issue
    # 1553, owner 16.12.2026) + the strih-pp cameras' added frame. Its program pin is the same in both layouts.
    # issue 1553 (18.12.2026): 330 = 340 - 10 for the +10 ms Dante resend reserve from dsg (stream-pp.env).
    # issue 1764 (30.12.2026): 250 = 330 - 80, measured on air (stream-pp.env).
    STREAM_PP: {AUDIO_KEY: str(250 + CAMERA_RESERVE_AUDIO_MS)},
    STREAM_SNV: {PIN_KEY: "893"},
}


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class LayoutError(Exception):
    """A refusal: nothing was changed (or everything was put back)."""


def _merged(*values: str) -> str:
    """The entries of several list facts as one list, in camera order (`N`, `N:PORT`, `N=RELAY`)."""
    entries = [e for v in values if v != NONE for e in v.split()]
    return " ".join(sorted(entries, key=lambda e: int(e.replace("=", ":").split(":")[0]))) or NONE


# Owner 1.12.2026 ("odober jednu kameru!"): strih-snv cannot decode 7 JPEG XS cameras (issue 1569 audit),
# so the joint layout leaves these cameras out of every list: no strih lists them, their cambox gets no
# JPEG XS target and the E2E does not measure them. Empty it to bring a camera back with its port.
# Owner 1.12.2026 ~17:20: "Na zajtra musia byt funkcne kamery 13467": the joint rig is cam1 cam3 cam4 cam6
# cam7; cam2 (the painter box, its painter role keyed off PAINTER_IP stays) and cam5 are left out.
# 2.12.2026 the 6-camera rig (JOINT_OFF ("2",), for the 5.12 concert's 134567) was MEASURED and failed under
# the event load: E2E 46836302239, strih program avg_frame_ms 28.4 (18.8 with 5), 209 lagged frames in 6 min,
# ~2400 FIFO underruns per JPEG XS input, copies/gaps ~230 per 30 s window, an 18.7 ms program-audio gap.
# So the rig stays at five until strih-snv's load is cut (issue 1569).
JOINT_OFF = ("2", "5")

# Issue 1569 audit (1.12.2026): six JPEG XS cameras at 5-8 bpp were more than strih-snv's CPU decodes, so the
# many-camera joint rig caps its camera inputs at 4 bpp (the receiver cap every receiver report carries, the
# ceiling of the sender's automatic). Owner 13.12.2026 (issue 1589): only the joint rig; separate has none.
JOINT_CAMERA_MAX_BPP = "4"


def _without(value: str, off: tuple) -> str:
    """A list fact (`N`, `N:PORT`, `N=RELAY`) without the entries of the cameras in `off`."""
    keep = [e for e in value.split() if e.replace("=", ":").split(":")[0] not in off] if value != NONE else []
    return " ".join(keep) or NONE


def joint_of(separate: dict, off: tuple = JOINT_OFF) -> dict:
    """Every camera on strih-snv with its relay and its JPEG XS input; strih-pp has none (issue 1569, the
    joint rig of 2.12.2026). Owner 1.12.2026: no joint camera arrives over NDI, so the moved cameras keep
    their JPEG XS port and their camboxes send to strih-snv. strih-snv keeps its pin (70) and its audio offset
    and caps its camera inputs at JOINT_CAMERA_MAX_BPP (issue 1589);
    strih-pp has no camera, so no offset, and stream-pp's offset drops the strih-pp cameras' added frame (issue
    1553). The cameras in `off` are left out of every list."""
    snv, pp = separate[SNV], separate[PP]
    joined = dict(snv)
    for key in ("STRIH_CAMERAS", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS"):
        joined[key] = _without(_merged(snv[key], pp[key]), off)
    joined["STRIH_JXS_CAMERA_MAX_BPP"] = JOINT_CAMERA_MAX_BPP
    stream = {AUDIO_KEY: str(int(separate[STREAM_PP][AUDIO_KEY]) - CAMERA_RESERVE_AUDIO_MS)}
    picture = {PIN_KEY: str(int(separate[STREAM_SNV][PIN_KEY]) + JOINT_PROGRAM_PIN_ADD_MS)}
    return {SNV: joined, PP: {key: NONE for key in (*KEYS, AUDIO_KEY)}, STREAM_PP: stream, STREAM_SNV: picture}


LAYOUTS = {"separate": SEPARATE, "joint": joint_of(SEPARATE)}


def marker_picture_lag_ms(layout: str) -> int:
    """How much later than its sound the test feed's picture arrives on stream-snv because of the LAYOUT: the
    joint pin waits for the dsg sound, but the E2E marker goes by XLR into mbc, never through dsg. The A/V gate
    adds it to its expected offset (rig_test_feed_av_expected_ms)."""
    return int(LAYOUTS[layout][STREAM_SNV][PIN_KEY]) - int(SEPARATE[STREAM_SNV][PIN_KEY])


# --- pure: the fact lines -----------------------------------------------------------------------------

def fact_values(text: bytes, box: str, keys: tuple = KEYS) -> dict:
    """{key: value} of the lines named in KEYS (the camera facts by default) of one fact file. A missing or
    repeated line is refused."""
    out = {}
    for line in text.split(b"\n"):
        key, sep, value = line.partition(b"=")
        name = key.decode("utf-8", "replace")
        if not sep or name not in keys:
            continue
        if name in out:
            raise LayoutError(f"{box}.env has {name} twice")
        out[name] = value.decode("utf-8", "backslashreplace")
    missing = [k for k in keys if k not in out]
    if missing:
        raise LayoutError(f"{box}.env has no {', '.join(missing)}")
    return out


def differences(texts: dict, layout: str) -> list:
    """What keeps the fact files ({box: bytes}) from being LAYOUT, one line per fact; [] = they are it."""
    out = []
    for box, facts in LAYOUTS[layout].items():
        have = fact_values(texts[box], box, tuple(facts))
        out += [f"{box}.env {k} is '{have[k]}', not '{facts[k]}'" for k in facts if have[k] != facts[k]]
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
    """{camN: (box, port)} of a layout, from its STRIH_CAMERAS and STRIH_JXS_CAMERAS; port None = NDI."""
    out = {}
    for box, facts in LAYOUTS[layout].items():
        if "STRIH_CAMERAS" not in facts:
            continue  # a stream box: only its audio offset or picture pin follows the layout
        ports = dict(e.split(":") for e in facts["STRIH_JXS_CAMERAS"].split() if e != NONE)
        for n in facts["STRIH_CAMERAS"].split():
            if n == NONE:
                continue
            if f"cam{n}" in out:
                raise LayoutError(f"layout {layout} lists cam{n} twice")
            out[f"cam{n}"] = (box, ports.get(n))
    return out


def problems_of(layout: str, rows: list) -> list:
    """The reasons gather()'s output is not LAYOUT; [] = fine. ROWS are its tab-separated lines:
    `ip BOX IP`, `target camN IP:PORT` (the JPEG XS lookup), `sink camN IP` (the log sink lookup) and
    `row camN` (the dsync fleet). Every camera needs exactly one of each, and no target is shared."""
    ips = {r[1]: r[2] for r in rows if r[0] == "ip"}
    want = expected_rows(layout)
    out = []
    for kind in ("target", "sink", "row"):
        names = [r[1] for r in rows if r[0] == kind]
        if sorted(names) != sorted(want):
            out.append(f"the {kind} rows name {sorted(names)}, not each of {sorted(want)} once")
    for kind, cam, *value in rows:
        if cam not in want or kind not in ("target", "sink"):
            continue
        box, port = want[cam]
        if kind == "target":
            expect = NONE if port is None else f"{ips.get(box)}:{port}"  # NONE: an NDI camera
        else:
            expect = ips.get(box)
        if value != [expect]:
            out.append(f"{cam}: the {kind} is {value}, not {expect} ({box})")
    targets = [r[2] for r in rows if r[0] == "target" and r[2:] != [NONE]]
    if len(set(targets)) != len(targets):
        out.append(f"two cameras share one JPEG XS target: {sorted(targets)}")
    return out


# --- the repository's own tools on a candidate (local processes only) ------------------------------------

_GATHER = r"""set -euo pipefail
cd "$1"
shift
. scripts/lib/strih-box-facts.sh
for box in $(strih_box_known); do
  (strih_box_load "$box" && printf 'ip\t%s\t%s\n' "$box" "$(strih_box_fact STRIH_IP)")
done
. scripts/lib/cambox-jxs-target.sh
. scripts/lib/dantesync-fleet.sh
for cam in "$@"; do
  target="$(cambox_jxs_target "$cam")"
  sink="$(remote_log_sink_ip "$cam")"
  # issue 1569: the target names strih.lan, which the venue router resolves to the camera's own strih;
  # judge it as that strih's address so a camera on the wrong strih still fails.
  case "$target" in "$CAMBOX_STRIH_HOST":*) target="${sink}:${target#*:}" ;; esac
  printf 'target\t%s\t%s\nsink\t%s\t%s\n' "$cam" "$target" "$cam" "$sink"
done
rows="$(_dantesync_fleet_camera_rows)"
printf '%s\n' "$rows" | while IFS='|' read -r cam _; do printf 'row\t%s\n' "$cam"; done
"""

_RENDER = ("import sys; sys.path.insert(0, sys.argv[1]); import video_nodes as v; "
           "sys.stdout.write(v.render(v.build()))")


def _run(argv: list, boxes: Path) -> str:
    """A local command's stdout. Only PATH, HOME and the locale are inherited, so no STRIH_* / OBS_FLEET /
    CAMERA_* override of the caller can change what the tools read."""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(STRIH_BOXES_DIR=str(boxes), DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes))
    r = subprocess.run(argv, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=120)
    if r.returncode != 0:
        raise LayoutError("the result does not validate:\n" + (r.stderr.strip() or f"{argv[0]} exited {r.returncode}"))
    return r.stdout


def gather(root: Path, boxes: Path, cams: list) -> list:
    """The tab-separated rows problems_of judges: every fact file through the real loader, then the real
    lookups (which refuse a camera two strih files list)."""
    out = _run(["bash", "-c", _GATHER, "rig-layout", str(root), *cams], boxes)
    return [line.split("\t") for line in out.splitlines()]


def validated_nodes(root: Path, layout: str, texts: dict) -> bytes:
    """Check TEXTS as LAYOUT on a temporary copy of the fact directory and return the video node module
    generated from that copy. Raises LayoutError with every reason."""
    with tempfile.TemporaryDirectory(prefix="rig-layout-") as tmp:
        boxes = Path(tmp) / "strih-boxes"
        shutil.copytree(_boxes(root), boxes)
        for box, text in texts.items():
            (boxes / f"{box}.env").write_bytes(text)
        problems = problems_of(layout, gather(root, boxes, sorted(expected_rows(layout))))
        if problems:
            raise LayoutError("the result does not validate:\n" + "\n".join(problems))
        return _run([sys.executable, "-B", "-c", _RENDER, str(root / "scripts")], boxes).encode()


# --- the files ---------------------------------------------------------------------------------------------

def _boxes(root: Path) -> Path:
    return root / "scripts" / "strih-boxes"


def _nodes_path(root: Path) -> Path:
    return root / "scripts" / "bundle_state_video_nodes.py"


def read_texts(root: Path) -> dict:
    return {box: (_boxes(root) / f"{box}.env").read_bytes() for box in SEPARATE}


def _replace(path: Path, data: bytes) -> None:
    """Replace PATH with DATA in one rename, keeping its mode. A failure leaves PATH as it was."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)  # gone when the interrupt came right after the rename
        raise


def apply_files(old: dict, new: dict) -> None:
    """Replace every file ({path: bytes}) whose bytes change. Refuses when a file no longer holds its OLD
    bytes. If a replacement fails, every file already replaced gets its old bytes back."""
    changed = [p for p in new if new[p] != old[p]]
    for path in changed:
        if path.read_bytes() != old[path]:
            raise LayoutError(f"{path} changed while the switch was being checked -- nothing was written")
    done = []
    try:
        for path in changed:
            done.append(path)  # before the write: an interrupt right after the rename is undone too
            _replace(path, new[path])
    except BaseException as e:
        for sig in _STOP_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)  # a second Ctrl-C must not stop the undo halfway
        lost = []
        for path in done:
            try:
                if path.read_bytes() != old[path]:
                    _replace(path, old[path])
            except OSError as undo:
                lost.append(f"{path}: {undo}")
        if lost:
            raise LayoutError(f"the write failed ({e}) and these files could NOT be put back "
                              "(restore them with git):\n" + "\n".join(lost)) from e
        if isinstance(e, OSError):
            raise LayoutError(f"the write failed ({e}) -- every file has its old content again") from e
        raise


def _known_layout(texts: dict) -> str:
    name = layout_of(texts)
    if name is None:
        raise LayoutError("neither layout:\n" + "\n".join(
            f"  not {n}: {d}" for n in LAYOUTS for d in differences(texts, n)))
    return name


def check(root: Path, texts: dict) -> str:
    """The layout's name when the repository is exactly that layout and everything validates."""
    name = _known_layout(texts)
    if validated_nodes(root, name, texts) != _nodes_path(root).read_bytes():
        raise LayoutError(f"{_nodes_path(root).name} is not what the fact files give "
                          "(scripts/video_nodes.py --write regenerates it)")
    return name


def set_layout(root: Path, target: str) -> str:
    """Switch the repository to TARGET; returns the line to print."""
    texts = read_texts(root)
    current = check(root, texts)
    if current == target:
        return f"already {target}, nothing changed"
    new_texts = plan(texts, target)
    nodes = _nodes_path(root)
    old = {_boxes(root) / f"{box}.env": text for box, text in texts.items()}
    new = {_boxes(root) / f"{box}.env": text for box, text in new_texts.items()}
    old[nodes] = nodes.read_bytes()
    new[nodes] = validated_nodes(root, target, new_texts)
    apply_files(old, new)
    files = "\n".join(f"  {p.relative_to(root)}" for p in new if new[p] != old[p])
    return (f"{current} -> {target}, changed:\n{files}\n"
            "Only the repository changed: no box was contacted and nothing was committed.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rig-layout.sh", description="Show, check or switch the rig layout in the "
                                 "repository (issue 1569). No box is contacted and nothing is committed.")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                    help="the repository root to work on (default: the one this script is in)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="name the layout, or say it's neither (exit 1)")
    sub.add_parser("check", help="show, plus the real fact loader, every lookup and the generated node list")
    sub.add_parser("marker-lag", help="ms the layout's picture pin puts the E2E marker's picture behind its sound")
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
        elif args.cmd == "marker-lag":
            print(marker_picture_lag_ms(_known_layout(read_texts(root))))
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
