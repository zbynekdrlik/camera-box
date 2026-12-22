#!/usr/bin/env python3
"""issue 1553 -- dev1 OBS loss pager: pages Discord when an OBS box loses picture or audio packets.

One pass per run (systemd/obs-loss-alert-watchdog.{service,timer}, every 60 s, no interactive
session): for every OBS box of BOTH venues read `GET http://<box>:8899/video-connections.json`
over HTTP ONLY (never ssh to a broadcast box, issue 1567), diff it against the previous read kept in
the state file and page per scripts/obs_loss_decision.py (the pure core: loss deltas, restart
re-baseline, the 60 s start window, one page per loss episode, unreachable).

Roster: every scripts/strih-boxes/<box>.env (STRIH_HOSTNAME; strih + stream roles of both venues),
dialled at its OBS_FLEET row host (strih-pp.remote.lan for PP, issue 1576). An unreadable box is
GRADED (pages) when its row is `always`, or `traveling` and home by the obs-fleet rule
(obs_fleet_table.fleet_is_home: the host resolves and its OBS-WS port answers); a traveling box that
is not home is AWAY. A retired row is skipped. Read through scripts/dantesync_fleet.py's readers --
no list here. Override: OBS_LOSS_BOXES="name|host|home-check ...".
A read whose `node` is not the box name (a DNS name pointing at another machine) is refused.

Delivery: `airuleset.py notify --dedup-key page:<check>:<episode epoch>`, the page: class the owner
policy lets through; airuleset caps one page per check per 10 min. Recovery = a log line only.

On-air change (issue 1591, scripts/obs_onair_change.py): after the loss pages the same reads are
compared with the previous pass, and a changed input latency or program audio sync offset (one
read-only OBS-WS request per box, bounded) pages once as `page:obs-change-<box>:...` with old -> new
and the time. Only in a production (scripts/lib/avsync-production.sh, asked only after a change was
found; unknown counts as one), never across an OBS restart, never while a rig lease covers the box or
(SNV) an E2E / rig-mode switch runs. The values stay in the state file under `pins`: the avsync
watchdogs read the current program delay there.

Seams (tests): OBS_LOSS_FETCH_DIR (read <dir>/<box>.json; a missing file = unreachable; <dir>/<box>.audio = the audio offset), AVSYNC_PRODUCTION,
AIRULESET_NOTIFY (the airuleset.py to run), OBS_FLEET_HOME (the obs-fleet force-list), --state,
--now, --dry-run (log the pages, send nothing, write no state). The pass holds an exclusive lock on
<state>.lock, so a manual run never interleaves with the timer, and saves the state after each box.
Exit 0 = pass done; 1 = a page could not be sent, a damaged state entry was reset or the state
could not be written (each logged).
"""
from __future__ import annotations

import argparse
import fcntl
import http.client
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

_SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPTS))
import obs_loss_decision as dec  # noqa: E402
import obs_onair_change as onair  # noqa: E402

PORT = 8899
PATH = "/video-connections.json"
FETCH_TIMEOUT_S = 5
NOTIFY_TIMEOUT_S = 20
AUDIO_TIMEOUT_S = 6
OWN_TIMEOUT_S = 5
# the SNV reading: the cam2 rig mode (20 s) and, when that is unreadable, the stream state (20 s)
PRODUCTION_TIMEOUT_S = 45
TZ = ZoneInfo("Europe/Bratislava")
DEFAULT_STATE = Path.home() / ".local/state/camera-box/obs-loss-alert-watchdog.json"
DEFAULT_NOTIFY = Path.home() / "devel/airuleset/airuleset.py"


def log(line: str) -> None:
    print(f"obs-loss: {line}", flush=True)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dantesync_fleet():
    return _load("dantesync_fleet")


def graded(box: str, home_check: str) -> bool:
    """Does an unreadable BOX page? `always` yes; `traveling` only while home (obs-fleet rule)."""
    if home_check == "always":
        return True
    if home_check != "traveling":
        return False
    return bool(_load("obs_fleet_table").fleet_is_home(box))


def roster() -> list:
    """[(box, host, home_check)] in fact-file order. Raises RuntimeError on a fact file without a
    hostname or a box with no OBS_FLEET row (a broken fact must fail the pass loudly)."""
    override = os.environ.get("OBS_LOSS_BOXES")
    if override:
        out = []
        for item in override.split():
            parts = item.split("|")
            if len(parts) != 3 or not all(parts):
                raise RuntimeError(f"OBS_LOSS_BOXES entry {item!r} is not name|host|home-check")
            out.append(tuple(parts))
        return out
    dsf = _dantesync_fleet()
    fleet = {r[0]: r for r in dsf.load_obs_fleet_table().fleet_rows()}
    out = []
    for f in sorted(dsf.strih_boxes_dir().glob("*.env")):
        name = dsf.fact_file(f).get("STRIH_HOSTNAME", "")
        if not name:
            raise RuntimeError(f"{f.name} has no STRIH_HOSTNAME")
        row = fleet.get(name)
        if row is None:
            raise RuntimeError(f"{f.name} names {name!r}, which is no OBS_FLEET row")
        if row[3] == "retired":
            continue
        out.append((name, row[1], row[3]))
    return out


def _valid(box: str, doc) -> str | None:
    """None when DOC is a usable endpoint read of BOX, else the reason it is not."""
    if not isinstance(doc, dict):
        return "not a JSON object"
    if doc.get("schema") != 1:
        return f"schema {doc.get('schema')!r}, expected 1"
    if str(doc.get("node", "")).casefold() != box.casefold():
        return f"answered as node {doc.get('node')!r}, not {box!r}"
    if not isinstance(doc.get("connections"), list):
        return "no connections list"
    return None


def fetch(box: str, host: str) -> tuple:
    """(doc, None) or (None, reason). Only the failures of a read are caught: they ARE the
    unreachable verdict, and the reason is logged and paged."""
    fixture_dir = os.environ.get("OBS_LOSS_FETCH_DIR")
    try:
        if fixture_dir:
            raw = (Path(fixture_dir) / f"{box}.json").read_bytes()
        else:
            with urllib.request.urlopen(f"http://{host}:{PORT}{PATH}", timeout=FETCH_TIMEOUT_S) as resp:
                raw = resp.read()
        doc = json.loads(raw)
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"[:200]
    reason = _valid(box, doc)
    return (None, reason) if reason else (doc, None)


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "boxes": {}}
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        log(f"ERROR: state {path} unreadable ({exc}) -- starting from an empty state (every box re-baselines)")
        return {"version": 1, "boxes": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("boxes"), dict):
        log(f"ERROR: state {path} has no boxes map -- starting from an empty state")
        return {"version": 1, "boxes": {}}
    return doc


def save_state(path: Path, doc: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".obs-loss-", dir=path.parent)
        with os.fdopen(fd, "w") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError as exc:
        log(f"ERROR: could not write the state {path}: {exc}")
        return False
    return True


def send_page(check: str, suffix: str, body: str) -> bool:
    key = f"page:{check}:{suffix}"
    notify = os.environ.get("AIRULESET_NOTIFY") or str(DEFAULT_NOTIFY)
    try:
        r = subprocess.run([sys.executable, notify, "notify", "--body", body, "--dedup-key", key],
                           capture_output=True, text=True, timeout=NOTIFY_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"ERROR: page {key} not sent: {exc}")
        return False
    if r.returncode != 0:
        log(f"ERROR: page {key} not sent: notify rc={r.returncode} {r.stderr.strip()[:300]}")
        return False
    log(f"PAGE sent ({key}): {body}")
    return True


def box_facts(box: str) -> tuple:
    """(venue, program audio input or None) of BOX from its fact file; ("", None) without one."""
    dsf = _dantesync_fleet()
    f = dsf.strih_boxes_dir() / f"{box}.env"
    if not f.is_file():
        return "", None
    facts = dsf.fact_file(f)
    audio = facts.get("STRIH_PROGRAM_AUDIO_INPUT", "")
    return facts.get("STRIH_VENUE", ""), (audio if audio and audio != "none" else None)


def read_audio(box: str, host: str, name) -> int | None:
    """The program audio sync offset in ms, None when it cannot be read (logged)."""
    if not name:
        return None
    fixture_dir = os.environ.get("OBS_LOSS_FETCH_DIR")
    try:
        if fixture_dir:
            f = Path(fixture_dir) / f"{box}.audio"
            return int(f.read_text()) if f.is_file() else None
        r = subprocess.run([sys.executable, str(_SCRIPTS / "obs_onair_change.py"), "read-audio",
                            "--host", host, "--input", name],
                           capture_output=True, text=True, timeout=AUDIO_TIMEOUT_S)
        if r.returncode == 0:
            return int(r.stdout)
        error = (r.stderr.strip().splitlines() or ["no output"])[-1]
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        error = str(exc)
    log(f"{box}: audio sync offset of {name!r} not read: {error[:200]}")
    return None


def _bash(script: str, timeout: int, *args) -> str | None:
    """stdout of a small bash helper over scripts/lib, None when it failed (logged)."""
    try:
        r = subprocess.run(["bash", "-c", script, "obs-loss", str(_SCRIPTS / "lib"), *args],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"ERROR: helper failed: {str(exc)[-200:]}")
        return None
    if r.returncode != 0:
        log(f"ERROR: helper rc={r.returncode} {r.stderr.strip()[-200:]}")
        return None
    return r.stdout


def snv_rig_activity() -> tuple:
    """(a fresh E2E / rig-mode TEST heartbeat, the epoch until which an EVENT switch marked itself)."""
    out = _bash('. "$1/rig-heartbeat.sh"; rig_heartbeat_active && echo hb=1; '
                'echo "until=$(cat "$(rig_own_switch_path)" 2>/dev/null || echo 0)"', OWN_TIMEOUT_S)
    facts = dict(ln.split("=", 1) for ln in (out or "").splitlines() if "=" in ln)
    until = facts.get("until", "0")
    return facts.get("hb") == "1", int(until) if until.isascii() and until.isdigit() else 0


def own_activity(box: str, venue: str, prev, now: float, snv: tuple) -> bool:
    """Do WE drive BOX now (or did an EVENT switch since its previous read)?"""
    if venue == "snv" and (snv[0] or snv[1] > (prev["read_at"] if prev else now)):
        return True
    # a name that is no lease atom (rc 2) asks for the whole rig
    out = _bash('. "$1/rig-lease.sh" || exit 1; rc=0; rig_lease_atom_holder "$2" >/dev/null 2>&1 || rc=$?; '
                'if [ "$rc" = 2 ]; then rc=0; rig_lease_atom_holder all >/dev/null || rc=$?; fi; echo "rc=$rc"',
                OWN_TIMEOUT_S, box)
    return (out or "").strip() == "rc=0"


def production(venue: str) -> str:
    """yes | no | unknown, the one reading the A/V alarms use."""
    out = _bash('. "$1/avsync-venues.sh"; . "$1/rig-mode-state.sh"; . "$1/avsync-production.sh"; '
                'avsync_venue_production_live "$2" "$(avsync_venue_ws_host "$2")"', PRODUCTION_TIMEOUT_S, venue)
    word = (out or "").strip()
    return word if word in ("yes", "no") else "unknown"


def onair_pass(doc: dict, reads: dict, now: float, dry_run: bool) -> tuple:
    """The change alert over this pass's READS {box: (host, read)}. Returns (rc, pages)."""
    rc, pages, asked = 0, 0, {}
    if not isinstance(doc.get("pins"), dict):
        doc["pins"] = {}
    pins = doc["pins"]
    snv = snv_rig_activity()
    for box, (host, read) in reads.items():
        venue, audio_input = box_facts(box)
        prev = pins.get(box)
        if prev is not None and not onair.valid(prev):
            log(f"ERROR: pin state of {box} is damaged -- reset, its values re-baseline")
            prev, rc = None, 1
        values = onair.watched(read, audio_input, read_audio(box, host, audio_input))
        st, found = onair.observe(prev, read.get("run_id"), values, now, own_activity(box, venue, prev, now, snv))
        if found:
            if venue not in asked:
                asked[venue] = production(venue) if venue else "unknown"
            log(f"{box}: changed {found} (production={asked[venue]})")
            if asked[venue] != "no":
                st["pending"] += found
        if onair.page_due(st, now):
            check, body = onair.check_name(box), onair.page_body(box, venue, st["pending"], TZ)
            if dry_run:
                log(f"[dry-run] WOULD page (page:{check}:{int(now)}): {body}")
            elif send_page(check, str(int(now)), body):
                onair.mark_paged(st, now)
                pages += 1
            else:
                rc = 1
        pins[box] = st
    return rc, pages


def run_pass(state_path: Path, now: float, dry_run: bool) -> int:
    cfg = dec.Config()
    doc = load_state(state_path)
    rc, pages, summary = 0, 0, []
    boxes, reads = roster(), {}
    for box, host, home in boxes:
        prev = doc["boxes"].get(box)
        if prev is not None and not dec.valid_state(prev):
            log(f"ERROR: state of {box} is damaged -- reset, the box re-baselines")
            prev, rc = None, 1
        read, error = fetch(box, host)
        st, actions = dec.step(prev, read, error, now, box, read is not None or graded(box, home), cfg, TZ)
        for act in actions:
            if act[0] == "log":
                log(act[1])
                continue
            _, kind, check, body = act
            suffix = str(int(st["episode"]["start"] if kind == "loss" else st["reach"]["down_since"]))
            if dry_run:
                log(f"[dry-run] WOULD page (page:{check}:{suffix}): {body}")
            elif send_page(check, suffix, body):
                dec.mark_paged(st, kind, now)
                pages += 1
            else:
                rc = 1
        doc["boxes"][box] = st
        if read is not None:
            reads[box] = (host, read)
        summary.append(f"{box}={'ok' if read else 'unread'}/{len(st['conns'])}"
                       f"{'/episode' if st['episode'] else ''}")
        if not dry_run and not save_state(state_path, doc):
            rc = 1
    # after every loss page: a slow OBS-WS or production reading never delays one
    change_rc, change_pages = onair_pass(doc, reads, now, dry_run)
    rc, pages = max(rc, change_rc), pages + change_pages
    if not dry_run and not save_state(state_path, doc):
        rc = 1
    log(f"pass end boxes={len(boxes)} {' '.join(summary)} pages={pages} rc={rc}"
        f"{' (dry-run: state not written)' if dry_run else ''}")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--now", type=float, default=None, help="epoch seconds (tests)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    args.state.parent.mkdir(parents=True, exist_ok=True)
    with open(args.state.with_name(args.state.name + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return run_pass(args.state, args.now if args.now is not None else time.time(), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
