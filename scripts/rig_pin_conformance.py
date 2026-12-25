#!/usr/bin/env python3
"""issue 1588 -- the rig pin conformance gate: every pinned rig app on every rig box, and every strih
`Cam N` scene on a live camera source.

WHY (owner 10.12.2026, verbatim): "mame dohodnute pin verzie appiek v rigu a ked sa ide do eventu tak
zistim ze nic z toho neplati ... uplne sa ignoruju camboxy". At the SNV rehearsal cam2/cam5 ran
camera-box 1.8.25 (fleet 1.8.30), cam5's relay sat off its pin, the strih shading service off its pin,
and Cam 2 / Cam 5 showed a JPEG XS input nothing sent to. Every gate read green: each one derives its
boxes from CAMERA_ACTIVE_SET, and none grades the relay / intercom / service pins or a scene's sender.

This module is the PURE decision (pytest, no rig). scripts/lib/rig-pin-conformance.sh does the reads
(one bounded ssh per box, the pins rendered on dev1 from this checkout) and calls the CLIs:

  boxes --dir DIR    grade the boxes. DIR holds one `<NN>-<box>.plan` per box (`key<TAB>value` lines:
                     name, role, layout 1|0, dial, ack, `expect<TAB>app<TAB>value`,
                     `error<TAB>app<TAB>text`) and, when the box answered, `<NN>-<box>.read` (the
                     on-box read, ending `END`).
  scenes             grade every `Cam N` scene of the strih OBS: every visible camera source must
                     deliver. --facts-file F (the gathered scene facts, a test / replay seam) or
                     --host H (read over obs-websocket, --facts-out F keeps what was read for a
                     re-grade), --jxs-facet F (event_jxs_windows_json's object for the strih) and
                     --plans-dir DIR (the boxes' plans: a camera that did not answer and is outside
                     the layout is not at this venue, its scene is a NOTE). Where vswitcher cuts (issue
                     1676): --vswitcher-file F (its /api/v1/cameras) instead, a camera = one row.
  phone              the rows on stdin -> one plain Slovak line for the EVENT Discord confirmation.

issue 1592 (the 12.12.2026 Poprad concert: cam4 ran on the Teradek receiver's 1280x720 @ 25 fps, cam1 /
cam3 went black, nothing flagged it): every camera that answers also gets ONE `(input) camN / capture`
row from its own `:8896/video.json` (the `video=` line of the same read): 1920x1080 at 59.94..60.06 fps,
a 5-s capture window at most 30 s old and a picture that is not black, else FAIL inside the layout and
NOTE outside it; an unreadable page or a camera-box without the format fails closed inside it.

Every row is `PASS|FAIL|NOTE (pin) <box> / <app>: ...` or `... (scene) Cam N / <input>: ...`; exit 0 =
no FAIL, 1 = a FAIL, and 3 = a FAIL that may heal by itself (`scenes`: only JPEG XS inputs whose sender
has not delivered a window yet; `boxes`: only camera inputs with no capture window yet or a page that
does not answer -- both a camera-box that just restarted). A box outside the layout that
does not answer is a NOTE; inside the layout (the strih's STRIH_CAMERAS or the measured set, and the
strih / stream boxes) it FAILs. Anything unreadable fails closed, never reads as a pass.
"""
import argparse
import calendar
import collections
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APPS = ("camera-box", "dsync", "bkshading-relay", "intercom-cambox", "bkshading-service")
JXS_KIND = "camera_box_jxs_source"
NDI_KIND = "ndi_source"
CAMERA_KINDS = (JXS_KIND, NDI_KIND)
CAM_SCENE_RE = re.compile(r"^Cam ([0-9]+)$")
_VER_RE = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?)")
_DSYNC_RE = re.compile(r"(?:dantesync|dsync) v?([0-9]+\.[0-9]+\.[0-9]+)")
# issue 1593: camera-box --version carries the build as semver metadata (`1.8.31+g<commit>`); the
# release part and, when the pin names one (`X.Y.Z+g<commit>`), the build are both graded.
_CAMERA_BOX_RE = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?)(?:\+([0-9A-Za-z]+))?")
_INTERCOM_RE = re.compile(r"^intercom-cambox v?(\S+)(?:.*\(([0-9a-f]+)\))?\s*$")
_SERVICE_RE = re.compile(r"^bkshading v?(\S+)\s*$")
# The on-box read keys (scripts/lib/rig-pin-conformance.sh rig_pin_read_cmd).
READ_KEY = {"camera-box": "camera-box", "bkshading-relay": "relay", "dsync": "dsync",
            "intercom-cambox": "intercom-cambox", "bkshading-service": "bkshading-service"}
# A relay that is not on the box at all = never provisioned for shading (bkshading-relay-version.sh's
# RELAY-NONE): named, never a FAIL. Every other app expected on a box must be there.
ABSENT_IS_NOTE = ("bkshading-relay",)
# issue 1612 (owner 16.12.2026): shading deploys its panel itself, at any time. Our pin must not make it
# wait, so a newer release is a NOTE; an older or unreadable one still FAILs (the 12.12.2026 incident).
AHEAD_IS_NOTE = ("bkshading-service",)
EXIT_HEALABLE = 3

SceneGrade = collections.namedtuple("SceneGrade", "rows ok healable")


def row(verdict, scope, box, what, text):
    """`<PASS|FAIL|NOTE> (<pin|scene>) <box> / <what>: <text>` (a box or scene name may hold spaces)."""
    return f"{verdict} ({scope}) {box} / {what}: {text}"


def _failed(rows):
    return any(r.startswith("FAIL ") for r in rows)


# --------------------------------------------------------------------------- the box grade

def parse_plan(text):
    """A `.plan` file -> {name, role, layout, dial?, ack?, expect: {app: [values]}, errors: {app: text}};
    None when it is not a complete plan (no name / role / layout)."""
    plan = {"expect": {}, "errors": {}}
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if parts[0] in ("name", "role", "layout", "dial", "ack", "excluded") and len(parts) == 2:
            plan[parts[0]] = parts[1]
        elif parts[0] == "expect" and len(parts) == 3 and parts[1] in APPS:
            plan["expect"].setdefault(parts[1], []).append(parts[2])
        elif parts[0] == "error" and len(parts) == 3 and parts[1] in APPS:
            plan["errors"][parts[1]] = parts[2]
    if not plan.get("name") or plan.get("role") not in ("cambox", "strih", "stream") \
            or plan.get("layout") not in ("0", "1"):
        return None
    return plan


def parse_read(text):
    """The on-box read -> {key: value}; None when the box gave no complete read (no `END` line: an
    unreachable box, a timed-out ssh, a cut read)."""
    if not isinstance(text, str):
        return None
    lines = text.splitlines()
    if "END" not in (ln.strip() for ln in lines):
        return None
    out = {}
    for ln in lines:
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def live_of(app, raw):
    """(state, version, commit): state `ok` with a version, else `absent` / `missing-binary` /
    `unreadable` (version None). The raw value is the read's: a bare token for camera-box and the relay
    (bkshading-relay-version.sh), the program's first --version line for the others."""
    if raw is None or raw == "" or raw == "unreadable":
        return ("unreadable", None, None)
    if raw in ("absent", "missing-binary"):
        return (raw, None, None)
    if app == "dsync":
        found = _DSYNC_RE.findall(raw)
        if found:
            return ("ok", found[-1], None)
    elif app == "intercom-cambox":
        m = _INTERCOM_RE.match(raw)
        if m:
            return ("ok", m.group(1), m.group(2))
    elif app == "bkshading-service":
        m = _SERVICE_RE.match(raw)
        if m:
            return ("ok", m.group(1), None)
    elif app == "camera-box":
        m = _CAMERA_BOX_RE.fullmatch(raw)
        if m:
            return ("ok", m.group(1), m.group(2))
    else:
        m = _VER_RE.fullmatch(raw)
        if m:
            return ("ok", m.group(1), None)
    return ("unreadable", None, None)


def _ahead(version, accepted):
    """`version` is a clean release newer than every accepted one."""
    nums = [tuple(map(int, v.split("."))) if re.fullmatch(r"\d+\.\d+\.\d+", v) else None
            for v in (version, *accepted)]
    return None not in nums and nums[0] > max(nums[1:])


def _want_text(want):
    return " or ".join(want)


def grade_app(name, app, want, error, raw):
    """One app on one answering box -> one row. `want` = the accepted values (`release X.Y.Z` /
    `commit <sha>` for intercom-cambox, a plain version otherwise)."""
    if error:
        return row("FAIL", "pin", name, app, f"the pin could not be read on dev1 ({error})")
    if not want:
        return row("FAIL", "pin", name, app, "no pin for it -- the gate cannot grade it")
    state, version, commit = live_of(app, raw)
    if state == "absent" and app in ABSENT_IS_NOTE:
        return row("NOTE", "pin", name, app, f"not installed on this box (pin {_want_text(want)})")
    if state != "ok":
        return row("FAIL", "pin", name, app, f"reads {state} ({raw or 'no answer'}), pin {_want_text(want)}")
    accepted = []
    for w in want:
        kind, _, value = w.partition(" ")
        if app == "intercom-cambox" and kind == "commit":
            if commit and len(commit) >= 7 and value.startswith(commit):
                return row("PASS", "pin", name, app, f"reads {version} ({commit}), the declared TEST build")
            accepted.append(f"test build {value[:12]}")
            continue
        if app == "intercom-cambox" and kind == "release":
            w = value
        w, _, build_pin = w.partition("+") if app == "camera-box" else (w, "", "")
        accepted.append(f"{w} ({build_pin})" if build_pin else w)
        if version == w and (not build_pin or commit == build_pin):
            build = f" ({commit})" if commit and app == "camera-box" else ""
            return row("PASS", "pin", name, app, f"reads {version}{build}, pin {w}")
    if app in AHEAD_IS_NOTE and _ahead(version, accepted):
        return row("NOTE", "pin", name, app, f"reads {version}, pin {_want_text(accepted)}: a newer release, "
                   "deployed by its own project -- move the pin")
    have = f"{version} ({commit})" if commit else version
    return row("FAIL", "pin", name, app, f"reads {have}, pin {_want_text(accepted)}")


def grade_box(plan, read_text):
    """One box -> its rows."""
    name, layout = plan["name"], plan["layout"] == "1"
    read = parse_read(read_text)
    if read is None and not plan.get("dial"):
        why = "; ".join(plan["errors"].values()) or "no address to dial"
        return [row("FAIL", "pin", name, "box", f"not read: {why}")]
    if read is None and plan.get("ack"):
        return [row("NOTE", "pin", name, "box", f"did not answer, acknowledged offline ({plan['ack']}) -- "
                    "not graded")]
    if read is None:
        if layout:
            return [row("FAIL", "pin", name, "box", f"did not answer, and it is in the layout ({plan['role']}) "
                         "-- its pinned apps are unverified")]
        return [row("NOTE", "pin", name, "box", "did not answer (outside the layout: not at this venue or "
                    "powered off) -- not graded")]
    apps = sorted(set(plan["expect"]) | set(plan["errors"]), key=APPS.index)
    if not apps:
        return [row("FAIL", "pin", name, "box", "no pinned app planned for it")]
    return [grade_app(name, app, plan["expect"].get(app), plan["errors"].get(app), read.get(READ_KEY[app]))
            for app in apps]


# --------------------------------------------------------------------------- the input grade (issue 1592)

# The one input every rig camera delivers: the Cam Links capture the camera's 1080p60 (59.94 = 60000/1001
# included). A constant beside the pins, never per box.
INPUT_WIDTH, INPUT_HEIGHT = 1920, 1080
INPUT_FPS_MIN, INPUT_FPS_MAX = 59.94, 60.06
# camera-box folds a window every 5 s; a newer window than this proves the capture still delivers.
INPUT_WINDOW_MAX_AGE_S = 30
# The newest window's MEASURED rate (frames / >= 5 s; ~60, an over-rate grabber ~61.5): a capture that
# negotiated 60 but delivers far off it (half rate, a stalling grabber) is no working input.
INPUT_WINDOW_FPS_MIN, INPUT_WINDOW_FPS_MAX = 55.0, 65.0
INPUT_NEEDS = f"needs {INPUT_WIDTH}x{INPUT_HEIGHT} @ 60"
# The input FAILs that heal by themselves within seconds: a camera-box that is starting (no 5-s window
# folded yet) or restarting (its page does not answer), and a black picture: the E2E calls the gate right
# after its parity aligns, and the painter align blanks the monitor the cameras film while it swaps the
# painter (release E2E 49234799519, 14.12.2026: cam2/cam3/cam5 read black p99=19 seven seconds after the
# swap, p99=255 a minute later). `boxes` exits EXIT_HEALABLE and the lib re-reads; a picture that stays
# black through every read still FAILs. A wrong format or rate never heals.
INPUT_HEALABLE = ("no 5-s capture window yet", "the input could not be read (unreadable", "the picture is black")
# The first 5-s window of a run also holds the capture start-up (the window clock starts before the first
# dequeue), so it may read under the rate band, or black while a receiver syncs: a window-derived FAIL of a
# read this soon after `run_start` is the healable "no window yet" (re-read), never final.
INPUT_FIRST_WINDOW_S = 12


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _fps_text(fps):
    return "?" if fps is None else f"{fps:g}"


def _utc_epoch(text):
    """`2026-12-12T17:00:00Z` (camera-box's rfc3339_utc) -> unix seconds, None when it is not that shape."""
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def input_verdict(raw):
    """The box's `video=` value (camera-box's /video.json on one line) -> (ok, text)."""
    if not raw or raw in ("unreadable", "no-curl"):
        return False, f"the input could not be read ({raw or 'no video= line'}: :8896/video.json gave nothing)"
    try:
        doc = json.loads(raw)
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        return False, "the input could not be read (:8896/video.json is not a JSON object)"
    fmt = doc.get("capture_format")
    if not isinstance(fmt, dict):
        return False, "camera-box serves no capture format (a build before issue 1592) -- the input is unverified"
    width, height, fps = _num(fmt.get("width")), _num(fmt.get("height")), _num(fmt.get("fps"))
    if (width, height) != (INPUT_WIDTH, INPUT_HEIGHT) or fps is None or not INPUT_FPS_MIN <= fps <= INPUT_FPS_MAX:
        size = f"{width if width is not None else '?'}x{height if height is not None else '?'}"
        return False, f"reads {size} @ {_fps_text(fps)} fps, {INPUT_NEEDS}"
    black, p99 = doc.get("black"), _num(doc.get("luma_p99"))
    window, read_at = _utc_epoch(doc.get("capture_window_at")), _utc_epoch(doc.get("read_at"))
    if window is None or not isinstance(black, bool) or p99 is None:
        return False, "no 5-s capture window yet -- the picture is unverified"
    if read_at is None:
        return False, "the page carries no readable read_at -- the window's age is unverified"
    if read_at - window > INPUT_WINDOW_MAX_AGE_S:
        return False, (f"the newest 5-s capture window is {read_at - window} s old (over {INPUT_WINDOW_MAX_AGE_S} s) "
                       "-- the capture stopped delivering")
    cap = _num(doc.get("capture_fps"))
    bad = None
    if cap is None or not INPUT_WINDOW_FPS_MIN <= cap <= INPUT_WINDOW_FPS_MAX:
        bad = (f"captures {_fps_text(cap)} fps in its newest window (a working input delivers "
               f"{INPUT_WINDOW_FPS_MIN:g}..{INPUT_WINDOW_FPS_MAX:g})")
    elif black:
        bad = f"the picture is black (luma p99={p99})"
    if bad is None:
        return True, f"{width}x{height} @ {_fps_text(fps)} fps, picture luma p99={p99}"
    start = _utc_epoch(doc.get("run_start"))
    if start is not None and 0 <= read_at - start < INPUT_FIRST_WINDOW_S:
        return False, f"no 5-s capture window yet past the camera-box start ({read_at - start} s ago; it {bad})"
    return False, bad


def grade_input(plan, read_text):
    """A camera that answered -> its ONE `(input) <cam> / capture` row; [] for a strih / stream box or a
    camera whose read is incomplete (its box row already names that)."""
    if plan["role"] != "cambox":
        return []
    read = parse_read(read_text)
    if read is None:
        return []
    ok, text = input_verdict(read.get("video"))
    if ok:
        return [row("PASS", "input", plan["name"], "capture", text)]
    if plan.get("excluded"):
        # issue 1547: a camera the run took out of measurement for having no picture is no E2E failure
        return [row("NOTE", "input", plan["name"], "capture",
                    f"{text} -- excluded from measurement ({plan['excluded']}, issue 1547): not graded")]
    if plan["layout"] == "1":
        return [row("FAIL", "input", plan["name"], "capture", text)]
    return [row("NOTE", "input", plan["name"], "capture", f"{text} -- outside the layout: not graded")]


def boxes_healable(rows):
    """True when every FAIL row is a camera input that heals by itself (INPUT_HEALABLE)."""
    fails = [r for r in rows if r.startswith("FAIL ")]
    return bool(fails) and all(
        r.startswith("FAIL (input) ") and r.split(": ", 1)[-1].startswith(INPUT_HEALABLE) for r in fails)


def read_dir(directory):
    """Every `<NN>-<box>.plan` in DIRECTORY, in name order -> [(stem, plan | None, read text | None)];
    None when the directory is unreadable."""
    try:
        plans = sorted(f for f in os.listdir(directory) if f.endswith(".plan"))
    except OSError:
        return None
    out = []
    for f in plans:
        with open(os.path.join(directory, f), encoding="utf-8", errors="replace") as fh:
            plan = parse_plan(fh.read())
        read_path = os.path.join(directory, f[:-5] + ".read")
        text = None
        if os.path.exists(read_path):
            with open(read_path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        out.append((f[:-5], plan, text))
    return out


def _excluded_rows(plan, rows):
    """The box rows of a camera the run took out of measurement (CAMERA_MEASURE_EXCLUDE): a FAIL is a NOTE that
    keeps its text. Such a camera may be lent to another project (vstack issue 130), so its programs are not
    this run's; every other plan's rows stay as they are."""
    if plan["role"] != "cambox" or not plan.get("excluded"):
        return rows
    return [f"NOTE {r[len('FAIL '):]} -- excluded from measurement ({plan['excluded']}, issue 1547): not graded"
            if r.startswith("FAIL ") else r for r in rows]


def grade_dir(directory):
    """Every planned box of DIRECTORY -> (rows, ok). A malformed plan or an empty / unreadable directory
    fails closed."""
    boxes = read_dir(directory)
    if boxes is None:
        return [row("FAIL", "pin", "-", "gate", f"the plan directory {directory} is unreadable")], False
    if not boxes:
        return [row("FAIL", "pin", "-", "gate", "no box was planned")], False
    rows = []
    for stem, plan, text in boxes:
        if plan is None:
            rows.append(row("FAIL", "pin", stem, "gate", "a malformed plan"))
            continue
        rows.extend(_excluded_rows(plan, grade_box(plan, text)))
        rows.extend(grade_input(plan, text))
    return rows, not _failed(rows)


AWAY_UNANSWERED = "did not answer and is outside the layout (not at this venue)"
AWAY_ANSWERING = "answers, but is outside the layout"


def away_cameras(directory):
    """{camera: why} for the cameras of DIRECTORY's plans whose `Cam N` scene is not graded: outside the
    layout (it did not answer: not at this venue; it answers: the event does not use it, ROZHODNUTE
    11.12.2026 on issue 1588, its pins are still graded), acknowledged offline, or excluded from measurement. An unreadable directory =
    none (every scene is then graded, fail-closed)."""
    away = {}
    for _stem, plan, text in read_dir(directory) or []:
        if plan is None or plan["role"] != "cambox":
            continue
        name = plan["name"]
        if plan.get("excluded"):
            away[name] = f"is excluded from measurement ({plan['excluded']}, issue 1547)"
            continue
        rows = grade_box(plan, text)
        if len(rows) == 1 and rows[0].startswith(f"NOTE (pin) {name} / box:"):
            away[name] = (f"is acknowledged offline ({plan['ack']})" if plan.get("ack") and text is None
                          else AWAY_UNANSWERED)
        elif plan["layout"] != "1" and parse_read(text) is not None:
            away[name] = AWAY_ANSWERING
    return away


# --------------------------------------------------------------------------- the scene grade

def _event_assert():
    """The EVENT contract's module: the ONE jxs-source window parser and its age bound."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import event_assert  # noqa: E402 -- beside this file, on the boxes' checkout and in the tests
    return event_assert


def _jxs_links(jxs_box):
    """The strih's JPEG XS facet -> {input name: (frames, age_s)} of each source's newest window, {} when
    the facet is readable but names no link, None when unread."""
    ea = _event_assert()
    if not ea._jxs_box_read(jxs_box):
        return None
    return ea._jxs_box_links(jxs_box) or {}


def scene_camera_inputs(scene, facts, _seen=None):
    """The camera inputs (ndi_source / camera_box_jxs_source) the ENABLED content of `scene` shows,
    nested scenes and groups included, in item order; None when a scene or group on the way is unread."""
    seen = set() if _seen is None else _seen
    if scene in seen:
        return []
    seen.add(scene)
    items = facts.get("scenes", {}).get(scene)
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict) or not it.get("enabled", True):
            continue
        src = it.get("name")
        if it.get("kind") in ("scene", "group"):
            inner = scene_camera_inputs(src, facts, seen)
            if inner is None:
                return None
            out.extend(n for n in inner if n not in out)
        elif (facts.get("inputs", {}).get(src) or {}).get("kind") in CAMERA_KINDS and src not in out:
            out.append(src)
    return out


def grade_source(src, facts, links):
    """One visible camera input -> (delivers, text, healable). An NDI input delivers when it names a
    sender; a JPEG XS input when its newest receive window carries frames and is fresh. `healable` = a
    JPEG XS input that only lacks a delivering window (its sender may be starting)."""
    info = facts["inputs"][src]
    if info["kind"] == NDI_KIND:
        sender = (info.get("settings") or {}).get("ndi_source_name")
        if not isinstance(sender, str) or not sender.strip():
            return False, "a visible NDI input with no sender -- black on program", False
        return True, f"NDI sender '{sender}'", False
    if links is None:
        return False, "the JPEG XS receive counter of the strih OBS could not be read", False
    frames, age = links.get(src, (None, None))
    if frames is None:
        return False, ("a visible JPEG XS input with no receive window -- nothing sends to it "
                       "(black on program)"), True
    if frames <= 0:
        return False, "a visible JPEG XS input with 0 frames in its newest window -- black on program", True
    max_age = _event_assert().JXS_WINDOW_MAX_AGE_S
    if age > max_age:
        return False, (f"its newest receive window is {age:.0f} s old (over {max_age:.0f} s) -- the "
                       "source stopped counting"), True
    return True, f"{frames} frames in the newest JPEG XS window", False


def _away_note(text, cam, why):
    return f"{text} -- {cam} {why}: not graded"


def grade_scenes(facts, jxs_box, away=frozenset()):
    """Every `Cam N` scene of the strih OBS must show at least one visible camera input, and EVERY visible
    camera input it shows must deliver: the stacking order is not graded, so a dead source above a live
    one (a frozen last frame on program) never reads as a pass. A scene whose camera N is `away` ({camera: why}
    from away_cameras; a plain set reads "did not answer outside the layout") has NOTE rows instead of FAILs.
    -> SceneGrade(rows, ok, healable): healable = every FAIL is a JPEG XS input still without frames."""
    if not isinstance(facts, dict) or not isinstance(facts.get("scenes"), dict) \
            or not isinstance(facts.get("inputs"), dict):
        return SceneGrade([row("FAIL", "scene", "strih", "scenes", "the strih OBS scenes could not be read")],
                          False, False)
    cams = sorted((s for s in facts["scenes"] if CAM_SCENE_RE.match(s)), key=lambda s: int(s.split()[1]))
    if not cams:
        return SceneGrade([row("FAIL", "scene", "strih", "scenes", "the strih OBS has no `Cam N` scene")],
                          False, False)
    links = _jxs_links(jxs_box)
    rows, healable = [], True
    for scene in cams:
        cam = f"cam{CAM_SCENE_RE.match(scene).group(1)}"
        why = (away.get(cam) if isinstance(away, dict) else (AWAY_UNANSWERED if cam in away else None))
        is_away = why is not None
        srcs = scene_camera_inputs(scene, facts)
        if not srcs:
            text = "a scene or group in it could not be read" if srcs is None else "no visible camera source"
            if is_away:
                rows.append(row("NOTE", "scene", scene, "items", _away_note(text, cam, why)))
            else:
                rows.append(row("FAIL", "scene", scene, "items", text))
                healable = False
            continue
        for s in srcs:
            ok, text, heal = grade_source(s, facts, links)
            if ok:
                rows.append(row("PASS", "scene", scene, s, text))
            elif is_away:
                rows.append(row("NOTE", "scene", scene, s, _away_note(text, cam, why)))
            else:
                rows.append(row("FAIL", "scene", scene, s, text))
                healable = healable and heal
    ok = not _failed(rows)
    return SceneGrade(rows, ok, (not ok) and healable)


def layout_cameras(directory):
    """The cameras of the layout by DIRECTORY's plans (the scene grade of vswitcher must see each of them)."""
    return [p["name"] for _stem, p, _text in read_dir(directory) or []
            if p is not None and p["role"] == "cambox" and p["layout"] == "1"]


def grade_vswitcher(page, layout, away=frozenset()):
    """issue 1676: the same question where vswitcher cuts and the OBS of the strih is off. PAGE = its
    `/api/v1/cameras`: every camera on it and every camera of the LAYOUT must come in. `away` as in grade_scenes.
    healable = every FAIL is a camera on the page without its signal (its capture program may have just started)."""
    if not isinstance(page, list) or not all(isinstance(c, dict) and isinstance(c.get("camera"), str) for c in page):
        return SceneGrade([row("FAIL", "scene", "strih", "cameras", "vswitcher's cameras could not be read")],
                          False, True)
    seen = {c["camera"]: c for c in page}
    rows, healable = [], True
    for cam in sorted(set(seen) | set(layout)):
        name, c = "Cam " + cam[3:], seen.get(cam)
        shown = _num(c.get("shown")) if c else None
        if c and c.get("signal") == "ok" and shown:
            rows.append(row("PASS", "scene", name, "vswitcher", f"signal ok over {c.get('way')}, {shown:.0f} pictures"))
            continue
        text = f"signal {c.get('signal')}, {shown} pictures" if c else "vswitcher does not know this camera"
        why = away.get(cam) if isinstance(away, dict) else (AWAY_UNANSWERED if cam in away else None)
        if why is not None:
            rows.append(row("NOTE", "scene", name, "vswitcher", _away_note(text, cam, why)))
        else:
            rows.append(row("FAIL", "scene", name, "vswitcher", text))
            healable = healable and c is not None
    if not rows:
        return SceneGrade([row("FAIL", "scene", "strih", "cameras", "vswitcher has no camera")], False, True)
    ok = not _failed(rows)
    return SceneGrade(rows, ok, (not ok) and healable)


def gather_scene_facts(rpc):
    """Read the strih OBS over obs-websocket (`rpc(type, data, ignore_err=True)` -> responseData or {})
    into the facts grade_scenes takes: the `Cam N` scenes and everything they reach, and the camera
    inputs' kinds + settings. Read-only; an unread request leaves its key out (graded as unread)."""
    facts = {"scenes": {}, "inputs": {}}
    scene_list = (rpc("GetSceneList", {}, ignore_err=True) or {}).get("scenes")
    inputs = (rpc("GetInputList", {}, ignore_err=True) or {}).get("inputs")
    if not isinstance(scene_list, list) or not isinstance(inputs, list):
        return None
    kinds = {i.get("inputName"): i.get("unversionedInputKind") or i.get("inputKind") for i in inputs
             if isinstance(i, dict)}
    for name, kind in kinds.items():
        if kind in CAMERA_KINDS:
            st = (rpc("GetInputSettings", {"inputName": name}, ignore_err=True) or {}).get("inputSettings")
            facts["inputs"][name] = {"kind": kind, "settings": st if isinstance(st, dict) else {}}
    groups = set()
    todo = [s.get("sceneName") for s in scene_list if isinstance(s, dict)
            and CAM_SCENE_RE.match(s.get("sceneName") or "")]
    while todo:
        scene = todo.pop()
        if scene in facts["scenes"]:
            continue
        req = "GetGroupSceneItemList" if scene in groups else "GetSceneItemList"
        items = (rpc(req, {"sceneName": scene}, ignore_err=True) or {}).get("sceneItems")
        if not isinstance(items, list):
            facts["scenes"][scene] = None  # unread: graded as unread, never dropped
            continue
        out = []
        for it in items:
            src = it.get("sourceName")
            if it.get("isGroup"):
                kind = "group"
                groups.add(src)
                todo.append(src)
            elif it.get("sourceType") == "OBS_SOURCE_TYPE_SCENE":
                kind = "scene"
                todo.append(src)
            else:
                kind = "input"
            out.append({"name": src, "enabled": bool(it.get("sceneItemEnabled", True)), "kind": kind})
        facts["scenes"][scene] = out
    return facts


def _obs_rpc(host, port, password):
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import strih_scenes  # the minimal OBS-WS client installed beside this file
    return strih_scenes.Obs(host, port, password).req


# --------------------------------------------------------------------------- the owner's phone line

_ROW_RE = re.compile(r"^FAIL \((pin|scene|input)\) (.+?) / (.+?): (.*)$")
_READ_PIN_RE = re.compile(r"^reads (.+?), pin (.+)$")
_READ_INPUT_RE = re.compile(r"^reads (.+?), needs (.+)$")
PHONE_MAX_ITEMS = 6


def _input_item(box, text):
    m = _READ_INPUT_RE.match(text)
    if m:
        return f"{box}: vstup {m.group(1)}, treba {m.group(2)}"
    if text.startswith("the picture is black"):
        return f"{box}: čierny obraz na vstupe"
    m = re.match(r"captures (\S+) fps", text)
    if m:
        return f"{box}: vstup má {m.group(1)} snímok/s, treba 60"
    if text.startswith("the newest 5-s capture window is"):
        return f"{box}: vstup neposiela snímky"
    return f"{box}: vstup sa nedá overiť"


def phone_line(rows):
    """The FAIL rows -> ONE plain Slovak line for the EVENT Discord confirmation (rig-mode puts it on top),
    "" when nothing failed. Names each box / app with the version read and its pin, each camera input with
    what it reads (issue 1592); never a command."""
    items, scopes = [], set()
    for r in rows:
        m = _ROW_RE.match(r.strip())
        if not m:
            continue
        scope, box, what, text = m.groups()
        scopes.add(scope)
        if scope == "input":
            items.append(_input_item(box, text))
            continue
        if scope == "scene":
            items.append(f"{box}: {what} bez obrazu" if what != "items" else f"{box}: nič neukazuje")
            continue
        lp = _READ_PIN_RE.match(text)
        if lp:
            items.append(f"{box} {what} má {lp.group(1)}, pin {lp.group(2)}")
        elif what == "box":
            items.append(f"{box} neodpovedá (patrí do zapojenia)")
        else:
            items.append(f"{box} {what}: nedá sa overiť")
    if not items:
        return ""
    more = f" a ďalšie ({len(items) - PHONE_MAX_ITEMS})" if len(items) > PHONE_MAX_ITEMS else ""
    if scopes == {"input"}:
        head = "⚠️ Vstup kamery NIE JE v poriadku, rig NIE JE pripravený na event: "
    elif "input" in scopes:
        head = "⚠️ Rig NIE JE pripravený na event (verzie appiek alebo vstup kamery): "
    else:
        head = "⚠️ Verzie appiek v rigu NESEDIA s dohodnutými pinmi, rig NIE JE pripravený na event: "
    return head + "; ".join(items[:PHONE_MAX_ITEMS]) + more + ". Napíš Claudovi, nech to opraví."


_LAYOUT_NOTE_RE = re.compile(r"^NOTE \(scene\) (Cam [0-9]+) / .*-- cam[0-9]+ " + re.escape(AWAY_ANSWERING) + ": ")


def layout_line(rows):
    """The scene NOTE rows of cameras that ANSWER but are outside the layout -> ONE plain Slovak line for
    the EVENT confirmation, "" when none: the layout is the declared truth, a black unused camera is no
    failure, but a wrong layout (10.12.2026: the event used cam2/cam5 while the layout said joint) must be
    visible. A camera that is not at the venue is no news."""
    cams = []
    for r in rows:
        m = _LAYOUT_NOTE_RE.match(r.strip())
        if m and m.group(1) not in cams:
            cams.append(m.group(1))
    if not cams:
        return ""
    return ("ℹ️ Kamery mimo zapojenia, na strihu bez obrazu: " + ", ".join(cams)
            + ". Ak ich na tomto evente používate, zapojenie je zlé, napíš Claudovi.")


# --------------------------------------------------------------------------- CLI

def _read_scene_facts(a):
    """The scene facts of the `scenes` call, or None (printed why on stderr: unread = FAIL, never a crash)."""
    try:
        if a.facts_file:
            with open(a.facts_file, encoding="utf-8") as fh:
                return json.load(fh)
        if a.host:
            facts = gather_scene_facts(_obs_rpc(a.host, a.port, a.password))
            if facts is not None and a.facts_out:
                with open(a.facts_out, "w", encoding="utf-8") as fh:
                    json.dump(facts, fh)
            return facts
    except (SystemExit, Exception) as e:  # noqa: BLE001 -- unread = FAIL, never a crash
        print(f"NOTE (scene) strih read: {type(e).__name__}: {e}", file=sys.stderr)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("boxes")
    b.add_argument("--dir", required=True)
    s = sub.add_parser("scenes")
    s.add_argument("--host")
    s.add_argument("--port", type=int, default=4455)
    s.add_argument("--password", default=os.environ.get("OBS_PASSWORD") or None)
    s.add_argument("--facts-file")
    s.add_argument("--facts-out", help="write the facts read over obs-websocket here (a re-grade reads them)")
    s.add_argument("--plans-dir", help="the boxes' plan directory: cameras not at this venue")
    s.add_argument("--vswitcher-file", help="vswitcher's /api/v1/cameras: it cuts, the scenes of the OBS are not read")
    s.add_argument("--jxs-facet", help="event_jxs_windows_json output; its `strih` key is read")
    sub.add_parser("phone", help="the gate's rows on stdin -> the Slovak phone line (empty: nothing failed)")
    sub.add_parser("layout", help="the gate's rows on stdin -> the Slovak line naming the answering black "
                                  "cameras outside the layout (empty: none)")
    a = ap.parse_args(argv)
    if a.cmd == "phone":
        print(phone_line(sys.stdin.read().splitlines()))
        return 0
    if a.cmd == "layout":
        print(layout_line(sys.stdin.read().splitlines()))
        return 0
    if a.cmd == "boxes":
        rows, ok = grade_dir(a.dir)
        rc = 0 if ok else (EXIT_HEALABLE if boxes_healable(rows) else 1)
    elif a.vswitcher_file:
        try:
            with open(a.vswitcher_file, encoding="utf-8") as fh:
                page = json.load(fh)
        except (OSError, ValueError):
            page = None
        rows, ok, healable = grade_vswitcher(page, layout_cameras(a.plans_dir) if a.plans_dir else [],
                                             away_cameras(a.plans_dir) if a.plans_dir else frozenset())
        rc = 0 if ok else (EXIT_HEALABLE if healable else 1)
    else:
        try:
            with open(a.jxs_facet or os.devnull, encoding="utf-8") as fh:
                jxs_box = (json.load(fh) or {}).get("strih")
        except (OSError, ValueError, AttributeError):
            jxs_box = None
        away = away_cameras(a.plans_dir) if a.plans_dir else frozenset()
        rows, ok, healable = grade_scenes(_read_scene_facts(a), jxs_box, away)
        rc = 0 if ok else (EXIT_HEALABLE if healable else 1)
    for r in rows:
        print(r)
    return rc


if __name__ == "__main__":
    sys.exit(main())
