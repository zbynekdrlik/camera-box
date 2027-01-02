#!/usr/bin/env python3
"""issue 1642 -- a release waits for the release test of the rig, which dcontroller owns.

  release_test_gate.py start --caller mediabox@X.Y.Z          the one step with START_DCONTROLLER_TOKEN; run_id to $GITHUB_OUTPUT
  release_test_gate.py ready [--commit SHA --wait-min N]      0 when every pin runs at SNV; before the merge, and before the test;
                                                              it waits while a computer brings itself to the bundle of SHA (issue 1791)
  release_test_gate.py measure --caller .. --run-id N --out D  wait for it and judge its report; 0 only for a proven pass

Contract: dcontroller's rig/README.md, "For a release of another project". The test measures what RUNS on the rig, so a
pass counts only when the report's versions are the pins of this commit. Whatever is not a proven pass fails.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import camera_active_default
import mediabox_manifest
from mediabox_wanted import PINS, pins  # noqa: F401  the one table of what pins what

RIG = "zbynekdrlik/dcontroller"
VENUE = "snv"
WAIT_MIN = 120          # how long the test waits for a free rig; with YouTube it takes about 50 min more
SCRIPTS = Path(__file__).resolve().parent
# what the test must have read, or the pass says nothing about this release
MEASURED = ("vcapture", "bkshading-relay", "cambox-tally", "intercom-cambox", "intercom-hub", "obs", "vswitcher")
# by scripts/mediabox_install.py, on the computers that say a `last_run`
SELF_INSTALLED = ("vswitcher", "streamer", "vcapture", "intercom-cambox", "cambox-tally", "bkshading-relay", "intercom-hub",
                  "strih-tally", "dsync")
SILENT_S = 180          # the machine service installs itself too, and while it is changed it does not answer


def judge(report, conclusion, want):
    """The reasons why this is not a proven pass of this release; empty = pass."""
    if not isinstance(report, dict) or not isinstance(report.get("steps"), list):
        return [f"the release test ended {conclusion} without a report"]
    why = [f"{key} is {report.get(key)!r}, not {val!r}" for key, val in
           (("kind", "release"), ("venue", VENUE), ("youtube", True), ("verdict", "pass")) if report.get(key) != val]
    steps = [s for s in report["steps"] if isinstance(s, dict)]
    for s in steps:
        if s.get("ok") is not True:
            why += [f"{s.get('step')}: {line}" for line in s.get("lines") or ["failed, no reason given"]]
    if conclusion != "success" and not why:
        why.append(f"the run ended {conclusion}")
    lines = [str(x) for s in steps if s.get("step") == "versions" for x in s.get("lines") or []]
    return why + wrong_versions(lines, want)


def wrong_versions(lines, want):
    """What `<box>: <program> <version>, ...` lines say against the pins, a program nobody named included."""
    why, seen = [], set()
    for line in lines:
        box, _, rest = line.partition(": ")
        for name, ver in re.findall(r"([a-z][a-z0-9-]*) v?(\d+\.\d+\.\d+)", rest):
            seen.add(name)
            if name in want and ver != want[name]:
                why.append(f"{box} runs {name} {ver}, this release pins {want[name]}: install it, then start the test again")
    return why + [f"the report has no version of {name}" for name in MEASURED if name not in seen]


def snv_boxes():
    """The boxes whose programs the test judges -> the status page of their machine service."""
    _, boxes = mediabox_manifest.load_facts(SCRIPTS)
    names = [f"strih-{VENUE}", f"stream-{VENUE}", *camera_active_default.active_set_from_env().split()]
    return {name: mediabox_manifest.agent_url(boxes[name]) for name in names}


def read_box(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def not_ready(docs, want):
    """docs: box -> its status page (None = no answer). The reasons why the test could only be refused."""
    silent = [box for box, doc in docs.items() if not isinstance(doc, dict) or not doc.get("services")]
    if silent:
        return [f"{box} does not tell its versions" for box in silent]
    return wrong_versions([f"{box}: " + ", ".join(f"{s['id']} {s['version']}" for s in doc["services"] if s.get("version"))
                           for box, doc in docs.items()], want)


def still_coming(docs, want, commit):
    """True when whatever is missing is brought by the computers themselves and none of them has given it up for COMMIT."""
    seen = set()
    for doc in docs.values():
        if not isinstance(doc, dict):
            return False
        last = (doc.get("update") or {}).get("last_run")
        for s in doc.get("services") or []:
            number = re.search(r"\d+\.\d+\.\d+", s.get("version") or "")
            if not number:
                continue
            seen.add(s["id"])
            if want.get(s["id"], number[0]) == number[0]:
                continue
            if s["id"] not in SELF_INSTALLED or not isinstance(last, dict):
                return False
            told = (last.get("programs") or {}).get(s["id"]) or {}
            if last.get("commit") == commit and told.get("result") in ("none", "back", "broken"):
                return False
    return all(name in SELF_INSTALLED for name in MEASURED if name not in seen)     # one that just starts has no version


def ready(a):
    end, since = time.monotonic() + a.wait_min * 60, {}
    while True:
        docs, want = {box: read_box(url) for box, url in snv_boxes().items()}, pins()
        why, now = not_ready(docs, want), time.monotonic()
        since = {box: since.get(box, now) for box, doc in docs.items() if doc is None}
        answer = {box: doc for box, doc in docs.items() if doc is not None}
        if not why or now >= end or any(now - t > SILENT_S for t in since.values()) or not still_coming(answer, want, a.commit):
            break
        print("  waiting for the computers to install themselves: " + "; ".join(why), flush=True)
        time.sleep(a.poll_s)
    for line in why:
        print(f"  {line}")
    print("::error::the release test could only be refused" if why else "every pin of this release runs at SNV")
    return 1 if why else 0


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=False)


def start(a):
    # never repeated: an answer that got lost may have started a test, and a second one takes the rig again
    inputs = {"venue": VENUE, "youtube": "true", "caller": a.caller, "wait_min": str(WAIT_MIN)}
    p = gh("api", f"repos/{RIG}/actions/workflows/release-test.yml/dispatches", "-f", "ref=main", "-F", "return_run_details=true",
           *(x for k, v in inputs.items() for x in ("-f", f"inputs[{k}]={v}")))
    try:
        run = json.loads(p.stdout)["workflow_run_id"] if p.returncode == 0 else None
    except (ValueError, KeyError, TypeError):
        run = None
    if type(run) is not int:
        print(f"::error::the release test was not started: {(p.stderr or p.stdout).strip()[-300:]}")
        return 1
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"run_id={run}\n")
    print(f"started https://github.com/{RIG}/actions/runs/{run} for {a.caller}")
    return 0


def follow(run, caller, poll, deadline):
    """The conclusion of the run, or a RuntimeError that says why it is not known."""
    end, bad, last = time.monotonic() + deadline, 0, ""
    while time.monotonic() < end:
        p = gh("api", f"repos/{RIG}/actions/runs/{run}")
        if p.returncode != 0:
            bad += 1
            if bad >= 20:       # about ten minutes of a GitHub that does not answer
                raise RuntimeError(f"GitHub did not answer {bad} times in a row: {p.stderr.strip()[-200:]}")
        else:
            bad, r = 0, json.loads(p.stdout)
            if r["status"] == "completed":
                if r.get("display_title") != f"release test of {VENUE} for {caller}":
                    raise RuntimeError(f"it is {r.get('display_title')!r}, not the test for {caller}")
                return r["conclusion"]
            if r["status"] != last:
                last = r["status"]
                print(f"the release test is {last}", flush=True)
        time.sleep(poll)
    raise RuntimeError(f"not finished after {deadline / 60:.0f} min")


def measure(a):
    url = f"https://github.com/{RIG}/actions/runs/{a.run_id}"
    try:
        want = pins()
        conclusion = follow(a.run_id, a.caller, a.poll_s, a.deadline_min * 60)
        for _ in range(5):
            p = gh("run", "download", str(a.run_id), "-R", RIG, "-n", "release-test", "-D", a.out)
            if p.returncode == 0:
                break
            time.sleep(a.poll_s)
        path = Path(a.out) / "report.json"
        why = judge(json.loads(path.read_text()) if path.is_file() else None, conclusion, want)
    except (RuntimeError, OSError, ValueError) as e:
        why = [str(e)]
    for line in why:
        print(f"  {line}")
    print(f"::error::the release test did not prove {a.caller}: {url}" if why else f"the release test PASSED for {a.caller}: {url}")
    return 1 if why else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.set_defaults(fn=start)
    r = sub.add_parser("ready")
    r.add_argument("--commit", help="the merge whose bundle the computers install")
    r.add_argument("--wait-min", type=float, default=0)
    r.add_argument("--poll-s", type=float, default=30)
    r.set_defaults(fn=ready)
    m = sub.add_parser("measure")
    m.add_argument("--run-id", type=int, required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--poll-s", type=float, default=30)
    m.add_argument("--deadline-min", type=float, default=225)
    m.set_defaults(fn=measure)
    for p in (s, m):
        p.add_argument("--caller", required=True, help="mediabox@<version>")
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
