#!/usr/bin/env python3
"""issue 1553 -- dev1 OBS loss pager: pages Discord when an OBS box loses picture or audio packets.

One pass per run (systemd/obs-loss-alert-watchdog.{service,timer}, every 60 s, no interactive
session): for every OBS box of BOTH venues read `GET http://<box>:8899/video-connections.json`
over HTTP ONLY (never ssh to a broadcast box, issue 1567), diff it against the previous read kept in
the state file and page per scripts/obs_loss_decision.py (the pure core: loss deltas, restart
re-baseline, the 60 s start window, one page per loss episode, unreachable).

Roster: every scripts/strih-boxes/<box>.env (STRIH_HOSTNAME; strih + stream roles of both venues),
dialled at its OBS_FLEET row host (strih-pp.remote.lan for PP, issue 1576) and graded by its row's
home-check (`always` pages unreachable, `traveling` is AWAY). A retired row is skipped. Read through
scripts/dantesync_fleet.py's readers -- no list here. Override: OBS_LOSS_BOXES="name|host|home ...".

Delivery: `airuleset.py notify --dedup-key page:<check>:<episode epoch>`, the page: class the owner
policy lets through; airuleset caps one page per check per 10 min. Recovery = a log line only.

Seams (tests): OBS_LOSS_FETCH_DIR (read <dir>/<box>.json; a missing file = unreachable),
AIRULESET_NOTIFY (the airuleset.py to run), --state, --now, --dry-run (log the pages, send nothing).
Exit 0 = pass done; 1 = a page could not be sent or the state could not be written (both logged).
"""
from __future__ import annotations

import argparse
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

PORT = 8899
PATH = "/video-connections.json"
FETCH_TIMEOUT_S = 5
TZ = ZoneInfo("Europe/Bratislava")
DEFAULT_STATE = Path.home() / ".local/state/camera-box/obs-loss-alert-watchdog.json"
DEFAULT_NOTIFY = Path.home() / "devel/airuleset/airuleset.py"


def log(line: str) -> None:
    print(f"obs-loss: {line}", flush=True)


def _dantesync_fleet():
    spec = importlib.util.spec_from_file_location("dantesync_fleet", _SCRIPTS / "dantesync_fleet.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


def _valid(doc) -> str | None:
    """None when DOC is a usable endpoint read, else the reason it is not."""
    if not isinstance(doc, dict):
        return "not a JSON object"
    if doc.get("schema") != 1:
        return f"schema {doc.get('schema')!r}, expected 1"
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
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"[:200]
    reason = _valid(doc)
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


def send_page(check: str, suffix: str, body: str, dry_run: bool) -> bool:
    key = f"page:{check}:{suffix}"
    if dry_run:
        log(f"[dry-run] WOULD page ({key}): {body}")
        return True
    notify = os.environ.get("AIRULESET_NOTIFY") or str(DEFAULT_NOTIFY)
    try:
        r = subprocess.run([sys.executable, notify, "notify", "--body", body, "--dedup-key", key],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"ERROR: page {key} not sent: {exc}")
        return False
    if r.returncode != 0:
        log(f"ERROR: page {key} not sent: notify rc={r.returncode} {r.stderr.strip()[:300]}")
        return False
    log(f"PAGE sent ({key}): {body}")
    return True


def run_pass(state_path: Path, now: float, dry_run: bool) -> int:
    cfg = dec.Config()
    doc = load_state(state_path)
    rc, pages = 0, 0
    boxes = roster()
    for box, host, home in boxes:
        read, error = fetch(box, host)
        st, actions = dec.step(doc["boxes"].get(box), read, error, now, box, home, cfg, TZ)
        for act in actions:
            if act[0] == "log":
                log(act[1])
                continue
            _, kind, check, body = act
            suffix = str(int(st["episode"]["start"] if kind == "loss" else st["reach"]["down_since"]))
            if send_page(check, suffix, body, dry_run):
                dec.mark_paged(st, kind)
                pages += 1
            else:
                rc = 1
        doc["boxes"][box] = st
        conns = len(st["conns"])
        ep = "open" if st["episode"] else "none"
        log(f"{box} ({host}): {'read ok' if read else 'unread'} conns={conns} episode={ep}")
    if not save_state(state_path, doc):
        rc = 1
    log(f"pass end boxes={len(boxes)} pages={pages} rc={rc}")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--now", type=float, default=None, help="epoch seconds (tests)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    return run_pass(args.state, args.now if args.now is not None else time.time(), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
