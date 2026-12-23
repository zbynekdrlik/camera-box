#!/usr/bin/env python3
"""Issue 1372 part B -- python twin of scripts/lib/dantesync-fleet.sh + the config-drift decision.

Three jobs, all PURE (no network):

1. The fleet list for python consumers. Python cannot source the bash lib, so this reads the SAME
   `DANTESYNC_FLEET` table (the env var when set, exactly like the bash `${DANTESYNC_FLEET:-...}`
   default, else the default block parsed out of the lib), walks the SAME camera_resolve arms in
   scripts/camera-set.sh (cam1, cam2, ... to the first unknown name), keeps each camera a venue's
   strih fact file lists (issue 1413: STRIH_CAMERAS + STRIH_CAMERA_DEV1_NET) and resolves `obs:<name>`
   addresses through scripts/obs_fleet_table.py. `rows()` prints byte-identical lines to the bash
   `dantesync_fleet_rows` (pinned by tests/python/test_dantesync_fleet_1372.py).

2. The clock-discipline classifier + the date-master verdict (issue 1372, dantesync 1.9.0): the
   python twin of clock_discipline_class / date_master_verdict in scripts/clock-offset-guard.sh,
   pinned against it by tests/fixtures/dantesync_clock_discipline_1372.tsv.

3. The config-drift decision. Each node's dantesync config.json is compared with ONE canonical
   template per role (scripts/dantesync-canonical-config.json): every template leaf must match, a
   node key the template lacks is an extra key (unless the template marks it {"$ignore": true}, a
   retired policy such as phase_slew under dantesync 1.9.0), and a file that starts with a byte-order mark is
   drift on its own (dantesync then ignores the whole file and runs on defaults -- the 13.9.2026
   PowerShell-write incident). The verdict is OK / DRIFT / UNKNOWN (unreadable or not JSON), with a
   named diff line per difference. Report-only: nothing here writes a config anywhere.

Roles (issue 1412): video | audio | ntp-master (the home venue, SNV) and the venue roles
`video-<venue>` / `ntp-master-<venue>` (`video-pp`, `ntp-master-pp`). A venue role locks to its
venue's grandmaster, read from that venue's NTP-master strih fact file (`venue_gm_host`, the twin of
the bash dantesync_fleet_venue_gm_host); every role with a template in
scripts/dantesync-canonical-config.json is valid here (ROLES).

CLI:
  dantesync_fleet.py rows
  dantesync_fleet.py gm-host ROLE
  dantesync_fleet.py template --role ROLE
  dantesync_fleet.py drift --role ROLE [--name NAME] [--templates PATH] CONFIG_FILE
Exit (drift): 0 = matches its template, 20 = DRIFT, 11 = UNKNOWN, 2 = usage.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import math
import os
import re
import sys
import time
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
FLEET_SH = _SCRIPTS / "lib" / "dantesync-fleet.sh"
CAMERA_SET_SH = _SCRIPTS / "camera-set.sh"
RIG_GM_SH = _SCRIPTS / "lib" / "rig-grandmaster.sh"
TEMPLATES_JSON = _SCRIPTS / "dantesync-canonical-config.json"
STRIH_BOXES_DIR = _SCRIPTS / "strih-boxes"
CAMERA_MAX = 99

# Every role that has a canonical template (the plain roles + the venue roles, issue 1412).
ROLES = tuple(json.loads(TEMPLATES_JSON.read_text())["roles"])
_VENUE = re.compile(r"(video|ntp-master)-([abcdefghijklmnopqrstuvwxyz0123456789]+)")
OK, DRIFT, UNKNOWN = "OK", "DRIFT", "UNKNOWN"
EXIT = {OK: 0, DRIFT: 20, UNKNOWN: 11}


def _load_obs_fleet_table():
    spec = importlib.util.spec_from_file_location("obs_fleet_table", _SCRIPTS / "obs_fleet_table.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bash_default(var: str, path: Path) -> str:
    """The `${VAR:-default}` default of a `VAR="${VAR:-...}"` assignment in a bash file (may span
    lines). The env var wins, exactly like bash."""
    env = os.environ.get(var)
    if env:
        return env
    m = re.search(r'^' + re.escape(var) + r'="\$\{' + re.escape(var) + r':-(.*?)\}"', path.read_text(),
                  re.MULTILINE | re.DOTALL)
    if not m:
        raise RuntimeError(f"dantesync_fleet: no {var} default found in {path}")
    return m.group(1)


_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_DIGITS = "0123456789"
_VENUE_NAME = re.compile(f"[{_LETTERS}][{_LETTERS}{_DIGITS}]*")
_NET_PREFIX = re.compile(f"[{_DIGITS}]+\\.[{_DIGITS}]+\\.[{_DIGITS}]+")


def _strih_boxes_dir() -> Path:
    return Path(os.environ.get("DANTESYNC_FLEET_STRIH_BOXES_DIR") or STRIH_BOXES_DIR)


def venue_cameras() -> list:
    """(file, venue, dev1-net, [camera numbers]) per strih fact file that lists cameras (the bash
    _dantesync_fleet_venue_cameras), in byte order of the file names."""
    out = []
    for f in sorted(_strih_boxes_dir().glob("*.env")):
        facts = _fact_file(f)
        cams = facts.get("STRIH_CAMERAS", "")
        if cams in ("", "none"):
            continue
        out.append((f.name, facts.get("STRIH_VENUE", ""), facts.get("STRIH_CAMERA_DEV1_NET", ""), cams.split()))
    return out


def camera_arms() -> dict:
    """{camN: IP} from the camera_resolve arms of scripts/camera-set.sh (the camera's venue-LAN
    address); the ONE python parse of those arms (issue 1540 reuses it for the video node list)."""
    return dict(re.findall(r"^\s*(cam[0-9]+)\)\s*CAMERA_IP=([0-9.]+);", CAMERA_SET_SH.read_text(),
                           re.MULTILINE))


def camera_rows() -> list:
    """One row per camera a venue lists, walked cam1, cam2, ... to the first unknown camera_resolve
    name (the bash _dantesync_fleet_camera_rows): a home-venue camera is `video` / `always` at its
    camera_resolve address, another venue's is `video-<venue>` / `reach` at its dev1 address. A camera
    listed twice, a bad venue name, a bad dev1 network or a fact dir that lists no camera at all
    raises RuntimeError."""
    arms = camera_arms()
    home = _bash_default("DANTESYNC_FLEET_HOME_VENUE", FLEET_SH)
    venues = venue_cameras()
    if not venues and "cam1" in arms:
        raise RuntimeError(f"dantesync_fleet: no strih fact file lists a camera in {_strih_boxes_dir()} "
                           "-- the camera fleet cannot be read (issue 1588)")
    rows = []
    for n in range(1, CAMERA_MAX + 1):
        ip = arms.get(f"cam{n}")
        if ip is None:
            break
        hits = [v for v in venues if str(n) in v[3]]
        if len(hits) > 1:
            raise RuntimeError(f"dantesync_fleet: cam{n} is listed by two venue fact files "
                               f"({hits[0][0]} and {hits[1][0]})")
        if not hits:
            continue
        name, venue, net, _ = hits[0]
        if not _VENUE_NAME.fullmatch(venue):
            raise RuntimeError(f"dantesync_fleet: {name} lists cam{n} but its STRIH_VENUE {venue!r} is not a venue name")
        if net == "direct":
            addr = ip
        elif _NET_PREFIX.fullmatch(net):
            addr = f"{net}.{ip.rsplit('.', 1)[1]}"
        else:
            raise RuntimeError(f"dantesync_fleet: {name} lists cam{n} but its STRIH_CAMERA_DEV1_NET {net!r} "
                               "is neither direct nor an A.B.C prefix")
        if venue == home:
            rows.append(f"cam{n}|{addr}|linux|video|always|root|")
        else:
            rows.append(f"cam{n}|{addr}|linux|video-{venue}|reach|root|")
    return rows


def off_layout_rows() -> list:
    """One home `reach` row per camera camera_resolve knows that NO strih fact file lists (the bash
    _dantesync_fleet_off_layout_rows, issue 1588: the joint layout's off cameras are home-rig boxes, rolled
    and version-gated while their ssh answers). Empty when no fact file lists a camera."""
    arms = camera_arms()
    venues = venue_cameras()
    if not venues:
        return []
    out = []
    for n in range(1, CAMERA_MAX + 1):
        ip = arms.get(f"cam{n}")
        if ip is None:
            break
        if not any(str(n) in v[3] for v in venues):
            out.append(f"cam{n}|{ip}|linux|video|reach|root|")
    return out


def rows() -> list:
    """Every current dantesync node as `name|addr|os|role|homegate|user|credvar` (the bash
    dantesync_fleet_rows order). A malformed row or an unknown obs-fleet name raises."""
    obs = _load_obs_fleet_table()
    obs_rows = {r[0]: r for r in obs.fleet_rows()}
    out = sorted(camera_rows() + off_layout_rows(), key=lambda r: int(r.split("|", 1)[0][3:]))
    for line in _bash_default("DANTESYNC_FLEET", FLEET_SH).splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        if len(parts) != 7 or not all(parts[:6]):
            raise RuntimeError(f"dantesync_fleet: malformed DANTESYNC_FLEET row {line!r}")
        name, addr, os_, role, homegate, user, credvar = parts
        if addr.startswith("obs:"):
            row = obs_rows.get(addr[4:])
            if row is None:
                raise RuntimeError(f"dantesync_fleet: row {name!r} names obs-fleet box {addr[4:]!r} absent from OBS_FLEET")
            if row[3] == "retired":
                continue
            addr = row[1]
        out.append("|".join([name, addr, os_, role, homegate, user, credvar]))
    return out


def role_venue(role: str):
    """The venue of a venue role (`video-<venue>` / `ntp-master-<venue>`), else None (the bash
    dantesync_fleet_role_venue)."""
    m = _VENUE.fullmatch(role or "")
    return m.group(2) if m else None


def _fact_file(path: Path) -> dict:
    """KEY=VALUE lines of a strih box fact file, PARSED (comments and blank lines skipped)."""
    out = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, _, val = line.partition("=")
        out[key] = val
    return out


# issue 1553: the public name other modules use (the program-audio sampler's advisory probe)
fact_file = _fact_file
# issue 1540: the public names the video node list generator (scripts/video_nodes.py) uses
strih_boxes_dir = _strih_boxes_dir
load_obs_fleet_table = _load_obs_fleet_table


def venue_gm_host(venue: str) -> str:
    """The PTP grandmaster of VENUE: STRIH_DANTE_GM of the ONE strih fact file with
    STRIH_VENUE=<venue> + STRIH_DANTESYNC_ROLE=server (the bash dantesync_fleet_venue_gm_host).
    None, two, or one without STRIH_DANTE_GM raises ValueError naming the venue."""
    boxes = _strih_boxes_dir()
    found = []
    for f in sorted(boxes.glob("*.env")):
        facts = _fact_file(f)
        if facts.get("STRIH_VENUE") == venue and facts.get("STRIH_DANTESYNC_ROLE") == "server":
            found.append((f.name, facts.get("STRIH_DANTE_GM", "")))
    if not found:
        raise ValueError(f"venue {venue!r} has no NTP-master strih fact file (STRIH_VENUE={venue} + "
                         f"STRIH_DANTESYNC_ROLE=server) in {boxes}")
    if len(found) > 1:
        raise ValueError(f"venue {venue!r} has {len(found)} NTP-master strih fact files "
                         f"({' '.join(n for n, _ in found)}) -- expected exactly one")
    name, gm = found[0]
    if not gm:
        raise ValueError(f"venue {venue!r} NTP-master fact file {name} has no STRIH_DANTE_GM")
    return gm


def audio_gm_standby() -> str:
    """DANTESYNC_AUDIO_GM_STANDBY of scripts/lib/dantesync-fleet.sh; the env var wins, like in bash."""
    env = os.environ.get("DANTESYNC_AUDIO_GM_STANDBY")
    if env is not None:
        return env
    m = re.search(r'^DANTESYNC_AUDIO_GM_STANDBY="\$\{DANTESYNC_AUDIO_GM_STANDBY-([^}]*)\}"', FLEET_SH.read_text(),
                  re.MULTILINE)
    if not m:
        raise RuntimeError(f"dantesync_fleet: no DANTESYNC_AUDIO_GM_STANDBY default found in {FLEET_SH}")
    return m.group(1)


def role_gm_host(role: str) -> str:
    """The grandmaster HOST a node of ROLE must lock to (the bash dantesync_fleet_role_gm_host)."""
    if role in ("video", "ntp-master"):
        return os.environ.get("RIG_GRANDMASTER_HOST") or re.search(
            r'^RIG_GRANDMASTER_HOST_DEFAULT="([^"]+)"', RIG_GM_SH.read_text(), re.MULTILINE).group(1)
    if role == "audio":
        return _bash_default("DANTESYNC_AUDIO_GM_HOST", FLEET_SH)
    venue = role_venue(role)
    if venue is not None:
        return venue_gm_host(venue)
    raise ValueError(f"unknown role {role!r} (expected video, audio, ntp-master, video-<venue> or "
                     "ntp-master-<venue>)")


# ---------------------------------------------------------------------------------------------
# clock discipline + date master (issue 1372, dantesync 1.9.0) -- the python twin of
# clock_discipline_class / clock_discipline_unlocked / date_master_verdict in
# scripts/lib/dantesync-clock-discipline.sh (sourced by scripts/clock-offset-guard.sh). Both are
# pinned by ONE table, tests/fixtures/dantesync_clock_discipline_1372.tsv.
# ---------------------------------------------------------------------------------------------

PTP_PHASE_LOCK, LEGACY_SLEW, LEGACY_NO_SLEW = "PTP_PHASE_LOCK", "LEGACY_SLEW", "LEGACY_NO_SLEW"


def _status_dict(status) -> dict:
    """A /status blob as a dict: a dict passes through, JSON text is parsed, anything else is {}."""
    if isinstance(status, dict):
        return status
    try:
        parsed = json.loads(status) if status else {}
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def classify_clock_discipline(status) -> str:
    """PTP_PHASE_LOCK / LEGACY_SLEW / LEGACY_NO_SLEW / UNKNOWN for one node's /status.

    `ptp_phase_lock` + `ptp_phase_locked` true is the dantesync 1.9.0 phase lock. An absent, null
    or empty `clock_discipline` (an older build) or `legacy` is graded on `phase_slew_enabled`
    (#1215). Anything else -- a non-string value, an unknown one, or a phase lock that is not locked
    -- is UNKNOWN here; clock_discipline_unlocked names the last case so a consumer can fail it."""
    s = _status_dict(status)
    disc = s.get("clock_discipline")
    if disc == "ptp_phase_lock":
        return PTP_PHASE_LOCK if s.get("ptp_phase_locked") is True else UNKNOWN
    if disc in (None, "", "legacy"):
        slew = s.get("phase_slew_enabled")
        if slew is True:
            return LEGACY_SLEW
        if slew is False:
            return LEGACY_NO_SLEW
    return UNKNOWN


def clock_discipline_unlocked(status) -> bool:
    """True iff clock_discipline is ptp_phase_lock AND ptp_phase_locked is false: the phase lock
    does not own the clock (a read, wrong state -- the named PTP-PHASE UNLOCKED failure)."""
    s = _status_dict(status)
    return s.get("clock_discipline") == "ptp_phase_lock" and s.get("ptp_phase_locked") is False


_US_LIMIT = 10 ** 15  # the bash twin grades at most 15 integer digits


def _ms_to_us(value):
    """Integer microseconds of a millisecond number (half-even, like bash printf %.0f); None for a
    non-number, a non-finite value, or |us| >= 1e15 (the bash twin's integer limit)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int) and abs(value) >= _US_LIMIT:
        return None  # a JSON integer too large for a float (math.isfinite would overflow)
    if not math.isfinite(value):
        return None
    us = value * 1000
    if not math.isfinite(us) or abs(us) >= _US_LIMIT:
        return None
    us = int(round(us))
    return us if abs(us) < _US_LIMIT else None


DATE_MICRO_BOUND_MS_DEFAULT = "5"
_BOUND_SHAPE = re.compile(r"[0-9]+(\.[0-9]+)?")


def date_micro_bound_ms() -> str:
    """The micro bound (ms) a dantesync 1.11.0 date master is graded on: DANTESYNC_DATE_MICRO_BOUND_MS,
    or 5 when it is unset or empty (the bash twin's `${DANTESYNC_DATE_MICRO_BOUND_MS:-5}`)."""
    return os.environ.get("DANTESYNC_DATE_MICRO_BOUND_MS") or DATE_MICRO_BOUND_MS_DEFAULT


def _positive_bound_us(bound_ms):
    """Integer us of a positive plain-decimal ms string (the micro or the daily bound); None for any
    other shape or a zero bound (the bash twin's _positive_bound_us)."""
    text = str(bound_ms)
    if not _BOUND_SHAPE.fullmatch(text):
        return None
    us = _ms_to_us(float(text))
    return us if us is not None and us > 0 else None


# --- the dantesync 1.12.0 NIGHTLY date mode (date_correction_mode "daily", PR 123) ------------
# The twin of the bash `date_master_mode_class` / `_date_daily_*` / `_date_master_daily_verdict`.
# The pure decisions take "now" as an argument; date_now_s() is the ONE place it is read.

DATE_DAILY_BOUND_MS_DEFAULT = "3000"
DATE_DAILY_NEXT_MAX_S = 88200          # the next window within (now, now + 24 h 30 min]
DATE_DAILY_LAST_MAX_AGE_S = 93600      # the last nightly step within the last 26 h ...
DATE_DAILY_LAST_MAX_AHEAD_S = 1800     # ... or up to 30 min ahead (announced, not landed yet)
_RFC3339_UTC_SECOND = re.compile(
    r"[1-9][0-9]{3}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z")


def date_daily_bound_ms() -> str:
    """The daily bound (ms) a dantesync 1.12.0 daily-mode date master is graded on:
    DANTESYNC_DATE_DAILY_BOUND_MS, or 3000 when unset or empty (bash `${...:-3000}`)."""
    return os.environ.get("DANTESYNC_DATE_DAILY_BOUND_MS") or DATE_DAILY_BOUND_MS_DEFAULT


def date_now_s():
    """"now" (Unix seconds) for the nightly-schedule grade: DANTESYNC_DATE_NOW_S when set (tests pin
    it, as text -- the decisions validate it), else the wall clock (the bash `date +%s`)."""
    return os.environ.get("DANTESYNC_DATE_NOW_S") or int(time.time())


def date_master_mode_class(status) -> str:
    """daily / other / unknown from `date_correction_mode`: "daily" -> daily; absent, null, "" or
    "micro" -> other (graded exactly as before 1.12.0); any other value -> unknown."""
    mode = _status_dict(status).get("date_correction_mode")
    if mode == "daily":
        return "daily"
    if mode in (None, "", "micro"):
        return "other"
    return "unknown"


def _utc_epoch(value):
    """Unix second of an RFC 3339 UTC second `YYYY-MM-DDTHH:MM:SSZ`; None for any other shape, an
    impossible date, or a second before 1970 (the bash twin's _date_daily_utc_epoch accepts only a
    non-negative epoch)."""
    if not isinstance(value, str) or not _RFC3339_UTC_SECOND.fullmatch(value):
        return None
    try:
        dt = datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    epoch = int(dt.replace(tzinfo=datetime.timezone.utc).timestamp())
    return epoch if epoch >= 0 else None


def _daily_next_state(s: dict, now_s) -> str:
    """ok / missing / past / far / unknown for date_daily_next_utc at NOW_S (bash
    _date_daily_next_state)."""
    now = _plain_int(now_s, max_digits=15)
    if now is None:
        return "unknown"
    raw = s.get("date_daily_next_utc")
    if raw is None:
        return "missing"
    epoch = _utc_epoch(raw)
    if epoch is None:
        return "unknown"
    if epoch <= now:
        return "past"
    return "far" if epoch - now > DATE_DAILY_NEXT_MAX_S else "ok"


def _daily_last_state(s: dict, now_s) -> str:
    """ok / none / stale / ahead / unknown for date_daily_last_step_ts at NOW_S (bash
    _date_daily_last_state): null = none (no nightly step since the master started), absent or not a
    non-negative integer of at most 15 digits = unknown."""
    now = _plain_int(now_s, max_digits=15)
    if now is None or "date_daily_last_step_ts" not in s:
        return "unknown"
    raw = s["date_daily_last_step_ts"]
    if raw is None:
        return "none"
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0 or raw >= _US_LIMIT:
        return "unknown"
    age = now - raw
    if age > DATE_DAILY_LAST_MAX_AGE_S:
        return "stale"
    return "ahead" if age < -DATE_DAILY_LAST_MAX_AHEAD_S else "ok"


def _daily_schedule_verdict(s: dict, now_s) -> str:
    """ok / out / unknown: out when the next window is missing/past/far or the last step
    stale/ahead (a read, wrong field wins), else unknown when either is unreadable, else ok."""
    nxt, last = _daily_next_state(s, now_s), _daily_last_state(s, now_s)
    if nxt in ("missing", "past", "far") or last in ("stale", "ahead"):
        return "out"
    if "unknown" in (nxt, last):
        return "unknown"
    return "ok"


def _date_master_daily_verdict(s: dict, margin_us, daily_bound_ms, now_s) -> str:
    """ok / out / unknown for a daily-mode date master (bash _date_master_daily_verdict). PURE:
    NOW_S is an argument, the clock is never read here."""
    sched = _daily_schedule_verdict(s, now_s)
    err_us = _ms_to_us(s.get("date_offset_error_ms"))
    bound_us = _positive_bound_us(daily_bound_ms)
    margin = _plain_int(margin_us, max_digits=15)   # validated here, like the bash twin
    if margin is None or err_us is None or bound_us is None:
        err_v = "unknown"
    else:
        err_v = "ok" if abs(err_us) <= bound_us + margin else "out"
    if "out" in (sched, err_v):
        return "out"
    if "unknown" in (sched, err_v):
        return "unknown"
    return "ok"


def date_master_micro_capable(status) -> bool:
    """True iff the /status carries date_correction_falling_behind (any value): a dantesync 1.11.0+
    node, whose date master is graded on its micro-corrections -- read from the status, never a
    version string."""
    return "date_correction_falling_behind" in _status_dict(status)


def _date_master_micro_verdict(s: dict, margin_us: int, micro_bound_ms) -> str:
    behind = s.get("date_correction_falling_behind")
    paused = s.get("date_micro_paused")
    if behind is True:
        return "out"
    if behind is not False or not isinstance(paused, bool):
        return "unknown"
    if paused:
        return "paused"
    err_us = _ms_to_us(s.get("date_offset_error_ms"))
    bound_us = _positive_bound_us(micro_bound_ms)
    if err_us is None or bound_us is None:
        return "unknown"
    return "ok" if abs(err_us) <= bound_us + int(margin_us) else "out"


def date_master_verdict(status, margin_us: int, micro_bound_ms=None) -> str:
    """none / ok / out / paused / unknown for one node's /status.

    Not the date master (`date_authority` != master) -> none. A master in date_correction_mode
    "daily" (dantesync 1.12.0) -> its nightly schedule + the daily bound at date_now_s() (decided
    FIRST: it also carries date_correction_falling_behind); an unknown mode -> unknown. A
    micro-capable master (dantesync 1.11.0) -> out on date_correction_falling_behind, paused on
    date_micro_paused, else |date_offset_error_ms| <= micro bound (MICRO_BOUND_MS, default
    date_micro_bound_ms()) + margin. Any other master (1.9.0 / 1.10.0) -> |date_offset_error_ms| <=
    date_step_bound_ms + margin."""
    s = _status_dict(status)
    if s.get("date_authority") != "master":
        return "none"
    mode = date_master_mode_class(s)
    if mode == "daily":
        return _date_master_daily_verdict(s, margin_us, date_daily_bound_ms(), date_now_s())
    if mode == "unknown":
        return "unknown"
    if date_master_micro_capable(s):
        # None or "" = the default, like the bash twin's `${3:-$DATE_MASTER_MICRO_BOUND_MS}`
        micro = date_micro_bound_ms() if micro_bound_ms in (None, "") else micro_bound_ms
        return _date_master_micro_verdict(s, margin_us, micro)
    err_us = _ms_to_us(s.get("date_offset_error_ms"))
    bound_us = _ms_to_us(s.get("date_step_bound_ms"))
    if err_us is None or bound_us is None or bound_us <= 0:
        return "unknown"
    return "ok" if abs(err_us) <= bound_us + int(margin_us) else "out"


_DIGITS = re.compile(r"[0-9]+")


def _plain_int(value, max_digits=None):
    """A non-negative integer from an int or a plain digit string (the bash twin's `^[0-9]+$`, with
    at most MAX_DIGITS digits); None for anything else (a bool, a sign, a fraction, "")."""
    if isinstance(value, bool):
        return None
    text = str(value) if isinstance(value, int) else value
    if not isinstance(text, str) or not _DIGITS.fullmatch(text):
        return None
    if max_digits is not None and len(text) > max_digits:
        return None
    return int(text)


def journal_date_grade(step_bound_us, margin_us, status, micro_bound_ms=None) -> str:
    """How a date-authority journal line `[NTP] offset:... (date authority, ..., step bound Nus)` is
    graded when the SAME node's /status is STATUS -- the bash journal_date_grade_from_step:

    none (STEP_BOUND_US not a positive integer, or MARGIN_US not a non-negative integer, each of at
    most 15 digits) | micro:<us> (a micro-capable date master, both flags false: micro bound + margin) |
    out (date_correction_falling_behind true) | paused (date_micro_paused true) | unknown (a flag
    that is not a JSON boolean, or an unreadable micro bound) | step:<us> (a /status with a
    date_authority that is not a micro-capable master: step bound + margin) | step-unread:<us> (no
    date_authority -- empty, not JSON, a pre-1.9.0 blob: step bound + margin, named by the consumer) |
    daily:<us> (a dantesync 1.12.0 daily-mode master with a live nightly schedule: daily bound +
    margin) | daily-out (its schedule is out) | daily-unknown (its schedule fields, an unknown
    date_correction_mode or the daily bound unreadable)."""
    step = _plain_int(step_bound_us, max_digits=15)
    margin = _plain_int(margin_us, max_digits=15)
    if step is None or step <= 0 or margin is None:
        return "none"
    s = _status_dict(status)
    auth = s.get("date_authority")
    if not isinstance(auth, str) or not auth:
        return f"step-unread:{step + margin}"
    if auth == "master":
        mode = date_master_mode_class(s)
        if mode == "daily":
            sched = _daily_schedule_verdict(s, date_now_s())
            bound_us = _positive_bound_us(date_daily_bound_ms())
            if sched == "out":
                return "daily-out"
            if sched == "ok" and bound_us is not None:
                return f"daily:{bound_us + margin}"
            return "daily-unknown"
        if mode == "unknown":
            return "daily-unknown"
    if auth != "master" or not date_master_micro_capable(s):
        return f"step:{step + margin}"
    behind = s.get("date_correction_falling_behind")
    paused = s.get("date_micro_paused")
    if behind is True:
        return "out"
    if behind is not False or not isinstance(paused, bool):
        return "unknown"
    if paused:
        return "paused"
    micro = date_micro_bound_ms() if micro_bound_ms in (None, "") else micro_bound_ms
    bound_us = _positive_bound_us(micro)
    return "unknown" if bound_us is None else f"micro:{bound_us + margin}"


# ---------------------------------------------------------------------------------------------
# config drift
# ---------------------------------------------------------------------------------------------

def load_templates(path: Path = TEMPLATES_JSON) -> dict:
    return json.loads(Path(path).read_text())["roles"]


def _resolve_tokens(value, role: str = "video"):
    """`@video_gm` = the video grandmaster of ROLE's venue (video-clock.lan for a plain role, the
    venue's grandmaster for a venue role, issue 1412); `@audio_gm` = the audio grandmaster,
    `@audio_gm_standby` = the device that leads the audio network when that one is off."""
    if isinstance(value, str):
        if value == "@video_gm":
            return role_gm_host(role if role_venue(role) else "video")
        if value == "@audio_gm":
            return role_gm_host("audio")
        if value == "@audio_gm_standby":
            return audio_gm_standby()
        return value
    if isinstance(value, list):
        return [_resolve_tokens(v, role) for v in value]
    if isinstance(value, dict):
        return {k: _resolve_tokens(v, role) for k, v in value.items()}
    return value


def template_for(role: str, templates: dict | None = None) -> dict:
    templates = load_templates() if templates is None else templates
    if role not in templates:
        raise ValueError(f"unknown role {role!r} (templates carry {', '.join(sorted(templates))})")
    return _resolve_tokens(templates[role], role)


def _is_rule(v) -> bool:
    return isinstance(v, dict) and len(v) == 1 and next(iter(v)) in ("$optional", "$any", "$ignore")


def _fmt(v) -> str:
    return json.dumps(v, sort_keys=True)


def _compare(tpl: dict, node: dict, prefix: str, diffs: list) -> None:
    for key, want in tpl.items():
        if key.startswith("_"):
            continue
        path = f"{prefix}{key}"
        if _is_rule(want):
            rule, arg = next(iter(want.items()))
            if rule == "$ignore":
                if arg is not True:
                    raise ValueError(f'{path}: "$ignore" takes only true (got {_fmt(arg)})')
                continue  # no longer a policy: present with any value, or absent (issue 1372)
            if key not in node:
                if rule == "$any":
                    diffs.append(f"{path}: missing (canonical: any value)")
                continue
            if rule == "$optional" and node[key] != arg:
                diffs.append(f"{path}: {_fmt(node[key])} (canonical {_fmt(arg)})")
            continue
        if key not in node:
            if isinstance(want, dict):
                # name every missing LEAF (e.g. system.phase_slew.enabled), not just the parent
                _compare(want, {}, path + ".", diffs)
            else:
                diffs.append(f"{path}: missing (canonical {_fmt(want)})")
            continue
        have = node[key]
        if isinstance(want, dict) and isinstance(have, dict):
            _compare(want, have, path + ".", diffs)
        elif have != want:
            diffs.append(f"{path}: {_fmt(have)} (canonical {_fmt(want)})")
    for key, have in node.items():
        if key.startswith("_") or key in tpl:
            continue
        diffs.append(f"{prefix}{key}: extra key {_fmt(have)} (not in the canonical template)")


def drift(raw: bytes | None, role: str, templates: dict | None = None) -> tuple:
    """(verdict, diffs) for one node's config.json bytes against its role template."""
    if not raw:
        return UNKNOWN, ["config.json could not be read (empty or unreachable)"]
    diffs = []
    if raw.startswith(b"\xef\xbb\xbf"):
        diffs.append("file starts with a UTF-8 byte-order mark: dantesync ignores the file and runs "
                     "on defaults (the PowerShell-write trap)")
        raw = raw[3:]
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return DRIFT, ["file is UTF-16 encoded (a PowerShell write): dantesync cannot read it and runs "
                       "on defaults"]
    try:
        node = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return UNKNOWN, [f"config.json is not valid JSON: {exc}"]
    if not isinstance(node, dict):
        return UNKNOWN, ["config.json is not a JSON object"]
    _compare(template_for(role, templates), node, "", diffs)
    return (DRIFT if diffs else OK), diffs


def render(name: str, role: str, verdict: str, diffs: list) -> str:
    lines = [f"node={name} role={role} verdict={verdict} diffs={len(diffs) if verdict != UNKNOWN else 0}"]
    lines += [f"  - {d}" for d in diffs]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dantesync_fleet.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rows", help="print every dantesync node row")
    g = sub.add_parser("gm-host", help="the grandmaster host a role must lock to")
    g.add_argument("role", choices=ROLES)
    t = sub.add_parser("template", help="print a role's canonical config (tokens resolved)")
    t.add_argument("--role", required=True, choices=ROLES)
    t.add_argument("--templates", default=str(TEMPLATES_JSON))
    d = sub.add_parser("drift", help="compare one node's config.json with its role template")
    d.add_argument("--role", required=True, choices=ROLES)
    d.add_argument("--name", default="node")
    d.add_argument("--templates", default=str(TEMPLATES_JSON))
    d.add_argument("config")
    ns = ap.parse_args(argv)
    if ns.cmd == "rows":
        print("\n".join(rows()))
        return 0
    if ns.cmd == "gm-host":
        print(role_gm_host(ns.role))
        return 0
    if ns.cmd == "template":
        print(json.dumps(template_for(ns.role, load_templates(ns.templates)), indent=2, sort_keys=True))
        return 0
    try:
        raw = Path(ns.config).read_bytes()
    except OSError:
        raw = None
    verdict, diffs = drift(raw, ns.role, load_templates(ns.templates))
    print(render(ns.name, ns.role, verdict, diffs))
    return EXIT[verdict]


if __name__ == "__main__":
    sys.exit(main())
