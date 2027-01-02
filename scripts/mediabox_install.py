#!/usr/bin/env python3
"""issue 1791 -- this computer installs the pinned version of its programs itself, and goes back when one is not well.

  mediabox-install                 one run: look, prepare, ask, switch, judge, and go back when it is not well
  mediabox-install --look          only say what a run would do; it changes nothing

Run as root by mediabox-install.timer. A bundle is one commit of mediabox (`scripts`, `systemd`, `BUNDLE.json`); its pins
say which versions belong to it and its own installers install them (scripts/mediabox-install-rows.sh). Going forward and
going back are the same call with another bundle: units and options always belong to the version. For each program `good`
names the bundle under which it was last seen well; without one nothing is switched.

Nothing is downloaded while dcontroller says no. A program is switched only when it says itself that nothing is broadcast or
recorded, and dcontroller gives a hold for this computer (dcontroller#478). Every answer that is not a plain yes is a no,
and the next run asks again. A version that was not well is written down and not tried again until its pin moves.

State: /var/lib/mediabox-install (bundles/, archives/, state.json); the last run: /run/mediabox-install/last.json, which the
machine service shows (:8893, `update`). Settings: /etc/mediabox/install.json {"bundle": the address of the folder
with the bundle, "may_change": dcontroller's address}; without that file it ends at once. Tests: tests/python/test_mediabox_install_1791.py.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

STATE = Path("/var/lib/mediabox-install")
RUN = Path("/run/mediabox-install")
CONFIG = Path("/etc/mediabox/install.json")
MACHINE = Path("/etc/mediabox/machine.json")
BUNDLE = "mediabox-box.tar.gz"
USER, HOME = "newlevel", "/home/newlevel"
HOLD_MIN = 15           # minutes asked of dcontroller; the hold ends by itself after them
INSTALL_S = 180         # an installer that takes longer is stopped; there and back fit into the hold
WELL_WITHIN_S = 120     # the program has to be well within this time after its restart
WELL_FOR_S = 30         # and to stay so for this long
LOOK_S = 5
RATE = "4M"             # bytes a second of a download; the card carries the picture

# program -> where it speaks, the pin, and the user's unit that is enabled when it is the chosen one of its computer
PROGRAMS = {
    "vswitcher": {"url": "http://127.0.0.1:8780", "target": "vswitcher.target"},
    "streamer": {"url": "http://127.0.0.1:8785", "target": "streamer.target"},
}


class No(Exception):
    """A reason why nothing is done now."""


class NotNow(No):
    """dcontroller does not let this computer change now."""


# --- decisions (pure) -------------------------------------------------------------------------------------------


def pinned(bundle, program):
    """The version X.Y.Z that BUNDLE pins for PROGRAM; None when it names none."""
    try:
        text = (Path(bundle) / "scripts" / f"{program}-release.pin").read_text()
    except OSError:
        return None
    m = re.search(rf"^{program.upper()}_RELEASE_TAG=v([0-9]+\.[0-9]+\.[0-9]+)$", text, re.M)
    return m.group(1) if m else None


def not_free(program, state):
    """Why PROGRAM must not be restarted now, by its own /api/v1/state; None when it may. Unreadable = not free."""
    try:
        if program == "streamer":
            live, rec = state["broadcast"]["on"], state["recording"]["on"]
        else:
            live, rec = {"no": False}.get(state["stream"]["live"], True), state["recording"]["active"]
    except (KeyError, TypeError):
        return "it does not say whether it is on the air"
    if live is not False:
        return "a broadcast runs"
    if rec is not False:
        return "a recording runs"
    return None


def not_well(program, want, status, rows, cameras_before=(), cameras=None, chosen=True):
    """Why PROGRAM is not well on version WANT; None when it is."""
    bad = [r.split("|", 1)[1] for r in rows if r.startswith("FAIL|(" + program)]
    if not any(r.startswith(f"OK|({program}-release)") for r in rows):
        bad = bad or ["its files were not graded"]
    if bad:
        return "; ".join(bad)
    if not chosen:      # the other program has this computer: its files are all there is to judge
        return None
    if not isinstance(status, dict):
        return "no status"
    if status.get("version") != want:
        return f"it runs {status.get('version')}, not {want}"
    if status.get("state") != "on":
        return f"it is {status.get('state')}"
    if status.get("health") != "ok":
        return f"it says {status.get('health')}: {'; '.join(map(str, status.get('problems') or [])) or 'no reason given'}"
    gone = [c for c in cameras_before if c not in (cameras or ())]
    return f"no picture from {', '.join(gone)}" if gone else None


def step(program, want, runs, chosen_bundle, good, refused):
    """(what, why): `mark` the bundle as good, `switch` to it, or `none`."""
    if want is None:
        return "none", "this release does not pin it"
    if want in refused:
        return "none", f"{want} was not well here before; it is not tried again"
    if runs == want:
        return ("none", "right") if good == chosen_bundle else ("mark", "right")
    if good is None:
        return "none", "no version is known to be well here yet, so there is no way back"
    return "switch", f"{runs or 'unknown'} -> {want}"


# --- the computer -----------------------------------------------------------------------------------------------


def log(text):
    print(f"mediabox-install: {text}", flush=True)


def write_json(path, data):
    new = path.with_name(f".{path.name}.new")
    new.write_text(json.dumps(data, indent=1) + "\n")
    new.chmod(0o644)
    new.replace(path)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def http(url, body=None, timeout=10):
    """The JSON answer of URL as a dict or list; No when there is none."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        raise No(f"{url} says {e.code}: {e.read(300).decode(errors='replace').strip()}") from e
    except (OSError, ValueError) as e:
        raise No(f"{url} gives no answer: {e}") from e


def maybe(url):
    try:
        return http(url, timeout=5)
    except No:
        return None


def chosen(program):
    return (Path(HOME) / ".config/systemd/user/default.target.wants" / PROGRAMS[program]["target"]).is_symlink()


def installed(program):
    """The version whose files the program's link names."""
    try:
        m = re.fullmatch(rf"{program}-v([0-9.]+)", os.readlink(Path(HOME) / ".local/lib" / program))
    except OSError:
        return None
    return m.group(1) if m else None


def cameras_with_picture(program):
    if program != "vswitcher":
        return []
    return [c["camera"] for c in maybe(PROGRAMS[program]["url"] + "/api/v1/cameras") or [] if c.get("signal") == "ok"]


def rows_call(bundle, verb, program, box):
    env = dict(os.environ)
    for name in PROGRAMS:
        env[f"{name.upper()}_RELEASE_CACHE"] = str(STATE / "archives" / name)
    return subprocess.run(
        ["bash", str(bundle / "scripts/mediabox-install-rows.sh"), verb, program, box, USER, HOME],
        env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=INSTALL_S, check=False)


def download(url, to):
    subprocess.run(["curl", "-fsSL", "--retry", "3", "--connect-timeout", "15", "--max-time", "900", "--limit-rate", RATE,
                    "-o", str(to), url], check=True, timeout=3000)


def fetch_bundle(base, may_change, box):
    """The folder of the bundle that BASE offers, unpacked whole and proved by the sha256 beside it. A new one is downloaded
    only when dcontroller lets this computer change: its card carries the picture of an event."""
    tmp = STATE / ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        download(f"{base}/{BUNDLE}.sha256", tmp / "sha256")
        want = (tmp / "sha256").read_text().split()[0]
        for have in sorted((STATE / "bundles").iterdir()):
            if (have / ".sha256").exists() and (have / ".sha256").read_text() == want:
                return have
        ask(may_change, box)
        download(f"{base}/{BUNDLE}", tmp / BUNDLE)
        if hashlib.sha256((tmp / BUNDLE).read_bytes()).hexdigest() != want:
            raise No("the bundle is not the one its sha256 names")
        (tmp / "tree").mkdir()
        with tarfile.open(tmp / BUNDLE) as tar:
            tar.extractall(tmp / "tree", filter="data")
        commit = json.loads((tmp / "tree/BUNDLE.json").read_text())["commit"]
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise No("the bundle names no commit")
        (tmp / "tree/.sha256").write_text(want)
        to = STATE / "bundles" / commit
        shutil.rmtree(to, ignore_errors=True)
        (tmp / "tree").replace(to)
        return to
    except (subprocess.SubprocessError, tarfile.TarError, OSError, ValueError, KeyError, IndexError) as e:
        raise No(f"no bundle from {base}: {e}") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def fetch_archive(bundle, program, may_change, box):
    """The program's archive into the cache, before the hold is taken: the switch itself needs no network."""
    want = pinned(bundle, program)
    sha = re.search(rf"^{program.upper()}_LINUX_AMD64_SHA256=([0-9a-f]{{64}})$",
                    (bundle / "scripts" / f"{program}-release.pin").read_text(), re.M)
    if not sha:
        raise No(f"the pin of {program} names no sha256")
    name = f"{program}-v{want}-linux-amd64.tar.zst"
    to = STATE / "archives" / program / f"v{want}" / name
    if to.exists() and hashlib.sha256(to.read_bytes()).hexdigest() == sha.group(1):
        return
    ask(may_change, box)
    to.parent.mkdir(parents=True, exist_ok=True)
    part = to.with_suffix(".part")
    try:
        download(f"https://github.com/zbynekdrlik/{program}/releases/download/v{want}/{name}", part)
        if hashlib.sha256(part.read_bytes()).hexdigest() != sha.group(1):
            raise No(f"the archive of {program} {want} is not the pinned one")
        part.replace(to)
    except (subprocess.SubprocessError, OSError) as e:
        raise No(f"the archive of {program} {want} did not come: {e}") from e
    finally:
        part.unlink(missing_ok=True)


def free_or_no(program):
    if not chosen(program):
        return
    why = not_free(program, http(PROGRAMS[program]["url"] + "/api/v1/state", timeout=5))
    if why:
        raise No(why)


def ask(may_change, box):
    """NotNow unless dcontroller plainly says that this computer may change."""
    try:
        answer = http(f"{may_change}/{box}")
    except No as e:
        raise NotNow(str(e)) from e
    if not isinstance(answer, dict) or answer.get("may") is not True:
        why = answer.get("why") if isinstance(answer, dict) else answer
        raise NotNow(f"dcontroller: {why or 'no'}")


def take(may_change, box, what):
    """dcontroller's hold for this computer; No unless it plainly gives one."""
    ask(may_change, box)
    lease = http(f"{may_change}/{box}/take", {"minutes": HOLD_MIN, "who": "zbynekdrlik/mediabox", "reason": what}).get("lease")
    if not lease:
        raise No("dcontroller gave no hold")
    return lease


def judge(bundle, program, box, before):
    """None when the program is well and stays so; the reason otherwise."""
    want = pinned(bundle, program)
    until, since, rows = time.monotonic() + WELL_WITHIN_S, None, None
    while True:
        if rows is None:    # it hashes the whole release: again only while it finds a fault
            rows = rows_call(bundle, "grade", program, box).stdout.splitlines()
        why = not_well(program, want, maybe(PROGRAMS[program]["url"] + "/api/status"), rows, before,
                       cameras_with_picture(program), chosen(program))
        now = time.monotonic()
        if why:
            since = None
            if now >= until:
                return why
            if not_well(program, want, None, rows, chosen=False):
                rows = None
        elif since is None:
            since = now
        elif now - since >= WELL_FOR_S:
            return None
        time.sleep(LOOK_S)


def put(bundle, program, box, before):
    """Install PROGRAM from BUNDLE and judge it: None, or why it is not well. It raises nothing: the way back follows."""
    try:
        done = rows_call(bundle, "install", program, box)
        for line in done.stdout.splitlines()[-20:]:
            log(f"  {line}")
        if done.returncode:
            return f"its installer ended with {done.returncode}"
        return judge(bundle, program, box, before)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as e:
        return f"{type(e).__name__}: {e}"


def switch(bundle, good, program, box, may_change, note, cut_off=False):
    """(result, text) of one switch; result is `done`, `back` (the former version again) or `broken`.

    NOTE(True) writes down that a switch has begun, before the first change. A run that dies in between leaves it there,
    and the next one (CUT_OFF) goes back without trying the version again.
    """
    want = pinned(bundle, program)
    if not cut_off:
        fetch_archive(bundle, program, may_change, box)
    fetch_archive(good, program, may_change, box)
    if not cut_off:         # a program left half installed may not answer at all
        free_or_no(program)
    lease = take(may_change, box, f"{program} {want}")
    try:
        before = []
        why = "its installation was cut off"
        if not cut_off:
            free_or_no(program)      # again: it may have gone on the air in between
            before = cameras_with_picture(program)
            note(True)
            log(f"{program} {want}: installing")
            why = put(bundle, program, box, before)
            if why is None:
                note(False)
                return "done", f"{want} is well"
        log(f"{program} {want} is not well: {why}; back to {pinned(good, program)}")
        worse = put(good, program, box, before)
        note(False)
        if worse is None:
            return "back", f"{want} was not well ({why}); {pinned(good, program)} runs again"
        return "broken", f"{want} was not well ({why}), and {pinned(good, program)} is not either: {worse}"
    finally:
        try:
            http(f"{may_change}/give", {"lease": lease})
        except No as e:
            log(f"the hold was not given back, it ends by itself: {e}")


def sweep(state):
    """Bundles and archives that no program needs any more."""
    keep = {p[k] for p in state["programs"].values() for k in ("good", "trying") if p.get(k)} | {state.get("bundle")}
    for d in (STATE / "bundles").iterdir():
        if d.name not in keep:
            shutil.rmtree(d)
    for name in PROGRAMS:
        have = {f"v{pinned(STATE / 'bundles' / c, name)}" for c in keep if c}
        for d in (STATE / "archives" / name).glob("v*"):
            if d.name not in have:
                shutil.rmtree(d)


def run(look):
    config = read_json(CONFIG, None)
    if config is None:
        log(f"no {CONFIG}: this computer does not install by itself")
        return 0
    box = json.loads(MACHINE.read_text())["name"]
    for d in (STATE / "bundles", STATE / "archives"):
        d.mkdir(parents=True, exist_ok=True)
    state = read_json(STATE / "state.json", {"programs": {}})
    told = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "programs": {}}
    rc = 0
    try:
        bundle = fetch_bundle(config["bundle"], config["may_change"], box)
    except NotNow as e:
        log(f"waits: {e}")
        told["waits"] = str(e)
        write_json(RUN / "last.json", told)
        return 0
    except No as e:
        log(str(e))
        told["error"] = str(e)
        write_json(RUN / "last.json", told)
        return 1
    state["bundle"] = told["commit"] = bundle.name
    for program in PROGRAMS:
        runs = installed(program)
        if runs is None:
            continue        # not on this computer
        mine = state["programs"].setdefault(program, {"good": None, "refused": []})
        want = pinned(bundle, program)
        what, why = step(program, want, runs, bundle.name, mine["good"], mine["refused"])
        tried = mine.get("trying")
        if tried:
            what, why = "switch", "an installation was cut off"

        def note(begun, program=program, mine=mine):
            mine["trying"] = bundle.name if begun else None
            write_json(STATE / "state.json", state)

        result = "waits" if what == "switch" else "none"
        if not look:
            try:
                if what == "mark":
                    fetch_archive(bundle, program, config["may_change"], box)
                    bad = not_well(program, want, maybe(PROGRAMS[program]["url"] + "/api/status"),
                                   rows_call(bundle, "grade", program, box).stdout.splitlines(), chosen=chosen(program))
                    if bad:
                        raise No(f"it runs {want} and is not well, so this is no way back: {bad}")
                    mine["good"], result = bundle.name, "good"
                elif what == "switch":
                    new = STATE / "bundles" / (tried or bundle.name)
                    result, why = switch(new, STATE / "bundles" / mine["good"], program, box, config["may_change"],
                                         note, cut_off=bool(tried))
                    if result == "done":
                        mine["good"] = new.name
                    else:
                        mine["refused"] = sorted({*mine["refused"], pinned(new, program)})
                        rc = 1
            except No as e:
                why = str(e)
        told["programs"][program] = {"runs": installed(program), "wanted": want, "result": result, "why": why}
        log(f"{program}: {result}: {why}")
        if not look:
            write_json(STATE / "state.json", state)
        if result in ("done", "back", "broken"):
            break           # one program in one run: the next one is judged on a computer that has settled
    if not look:
        sweep(state)
    write_json(RUN / "last.json", told)
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--look", action="store_true")
    args = ap.parse_args(argv)
    RUN.mkdir(parents=True, exist_ok=True)
    with open(RUN / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another run is going on")
            return 0
        return run(args.look)


if __name__ == "__main__":
    sys.exit(main())
