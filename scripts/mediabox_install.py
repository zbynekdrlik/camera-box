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

On a read-only root (a camera) the run works in /run/mediabox-install/work and the disk gets a copy of it in a short write
window, before a switch and after it; a camera has no `free` of its own, dcontroller's hold is the whole answer, and it is
well when it lost nothing it had: its picture may have been black before. Its small programs bring installers of their own,
with a window of their own; one that is off or not meant for this camera is left alone. While the intercom stands aside for
the rig's TEST only its files are changed; `aside` names that bundle until the intercom runs: then it is judged, and goes back.
Without any `good` the files found in place during a TEST become it: they are the only way back there is.
So does the library nstack that somebody put there by hand (found()). It is `aside` while no program has it loaded.

A bundle carries the machine service (`bin`) and this program. This program follows its bundle at the end of a run that
changed nothing: renew() says how, and why a faulty one does not stay for good.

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
import signal
import subprocess
import sys
import tarfile
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

STATE = Path("/var/lib/mediabox-install")
DISK = None             # on a read-only root: the STATE on the disk, while STATE is the copy in memory
RUN = Path("/run/mediabox-install")
CONFIG = Path("/etc/mediabox/install.json")
MACHINE = Path("/etc/mediabox/machine.json")
FORMER = Path("/usr/local/sbin/mediabox-install.former")     # written by mediabox_install_setup
FAILED = "MEDIABOX_INSTALL_FAILED"      # set for the former program: why the new one did not do this run
BUNDLE = "mediabox-box.tar.gz"
USER, HOME = "newlevel", "/home/newlevel"
WHO = "zbynekdrlik/mediabox"
HOLD_MIN = 15           # minutes asked of dcontroller; the hold ends by itself after them
INSTALL_S = 180         # an installer that takes longer is stopped; there and back fit into the hold
PREPARE_S = 900         # the download of a program that fetches itself, before the hold
WELL_WITHIN_S = 120     # the program has to be well within this time after its restart
WELL_FOR_S = 30         # and to stay so for this long
LOOK_S = 5
UNTOUCHED = "nothing was changed"       # what an installer of a small program says when it refused before its first change
ASIDE = "the rig took the card for its TEST: it is judged when it runs again"
RATE = "4M"             # bytes a second of a download; the card carries the picture

# program -> where it speaks, and the user's unit that is enabled when it is the chosen one of its computer. A program that is
# one `file` also names its pin and where its archive is; the others follow their name. `contract` = a small program: its row
# in the bundle says whether it is this computer's turn, fetches it and proves it, its status page says the rest; `on` = only on
# a `camera` or only on a computer with a writable root (`strih`). `bundled` = it lies in the bundle, its version is the bundle's.
# `library` = a file that another program has loaded: that one, the vcapture or the chosen one of its computer, speaks for it.
# `form` = how its pin writes the version; `needs` = what its page has to say `true` of, besides its health: a clock that runs
# but has not locked is not well.
# LAN = the address of this computer. `pins` names the pin of each computer; one it does not name takes `pin`.
PROGRAMS = {
    "vswitcher": {"url": "http://127.0.0.1:8780", "target": "vswitcher.target"},
    "streamer": {"url": "http://127.0.0.1:8785", "target": "streamer.target"},
    "vcapture": {"url": "http://127.0.0.1:8896", "file": "/usr/local/bin/vcapture", "pin": "capture-release.pin",
                 "tag": "CAPTURE_RELEASE_TAG", "sha256": "CAPTURE_LINUX_SHA256", "repo": "vstack",
                 "archive": "vcapture-linux-amd64.tar.gz"},
    "intercom-cambox": {"contract": True, "on": "camera", "url": "http://LAN:8793", "pin": "cambox-intercom-release.pin"},
    "cambox-tally": {"contract": True, "on": "camera", "url": "http://127.0.0.1:9247", "pin": "tally-release.pin",
                     "tag": "TALLY_RELEASE_TAG"},
    "autofocus": {"contract": True, "on": "camera", "url": "http://127.0.0.1:8797", "rests": True},     # off nearly always, and it answers
    "bkshading-relay": {"contract": True, "on": "camera", "url": "http://LAN:8771", "pin": "shading-release.pin",
                        "pins": "shading-release-boxes.txt", "tag": "SHADING_RELEASE_TAG"},
    "intercom-hub": {"contract": True, "on": "strih", "url": "http://127.0.0.1:8790", "pin": "intercom-vswitcher-release.pin",
                     "tag": "INTERCOM_RELEASE_TAG"},
    "strih-tally": {"contract": True, "on": "strih", "url": "http://127.0.0.1:9247", "pin": "tally-release.pin",
                    "tag": "TALLY_RELEASE_TAG"},
    "nstack": {"contract": True, "library": "/usr/lib/nstack/libnstack.so"},
    "dsync": {"contract": True, "url": "http://127.0.0.1:8898", "pin": "dantesync-version-gate.sh", "tag": "DANTESYNC_VERSION_PIN",
              "form": r'"\$\{DANTESYNC_VERSION_PIN:-([0-9]+\.[0-9]+\.[0-9]+)\}"', "needs": ("is_locked", "settled")},
    "mediabox-status": {"contract": True, "bundled": True, "url": "http://LAN:8893"},     # last: no release test waits for it
}


class No(Exception):
    """A reason why nothing is done now."""


class NotNow(No):
    """dcontroller does not let this computer change now."""


# --- decisions (pure) -------------------------------------------------------------------------------------------


def shell_name(program):
    return program.upper().replace("-", "_")


def pin_value(bundle, program, key, form):
    """The value of KEY (`tag` or `sha256`) in the pin of PROGRAM; None when it is not there in this FORM."""
    about = PROGRAMS.get(program, {})
    name = about.get(key) or f"{shell_name(program)}_{'RELEASE_TAG' if key == 'tag' else 'LINUX_AMD64_SHA256'}"
    scripts, pin = Path(bundle) / "scripts", about.get("pin", f"{program}-release.pin")
    try:
        if "pins" in about:
            box = re.escape(json.loads(MACHINE.read_text())["name"])
            mine = re.search(rf"^{box}[ \t]+(\S+)", (scripts / about["pins"]).read_text(), re.MULTILINE)
            pin = mine.group(1) if mine else pin
        text = (scripts / pin).read_text()
    except OSError:
        return None
    m = re.search(rf"^{name}={form}$", text, re.M)
    return m.group(1) if m else None


def pinned(bundle, program):
    """The version X.Y.Z that BUNDLE pins for PROGRAM; None when it names none, or was made before it carried the program."""
    if "bundled" in PROGRAMS.get(program, {}):
        here = (Path(bundle) / "bin" / program).is_file()
        return json.loads((Path(bundle) / "BUNDLE.json").read_text()).get("version") if here else None
    return pin_value(bundle, program, "tag", PROGRAMS.get(program, {}).get("form", r"v([0-9]+\.[0-9]+\.[0-9]+)"))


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


def not_well(program, want, status, rows, had=(), has=None, chosen=True, excused=()):
    """Why PROGRAM is not well on version WANT; None when it is. HAD and HAS are what works() said before and says now;
    EXCUSED are the problems it had before, and only those do not count."""
    bad = [r.split("|", 1)[1] for r in rows if r.startswith("FAIL|(" + program)]
    if not any(r.startswith(f"OK|({program}-release)") for r in rows):
        bad = bad or ["its files were not graded"]
    if bad:
        return "; ".join(bad)
    if not chosen:      # the other program has this computer: its files are all there is to judge
        return None
    if not isinstance(status, dict):
        return "no status"
    if str(status.get("version")).split("+")[0].removeprefix("v") != want:
        return f"it runs {status.get('version')}, not {want}"
    if status.get("state") != "on" and not (status.get("state") == "off" and PROGRAMS.get(program, {}).get("rests")):
        return f"it is {status.get('state')}"
    for need in PROGRAMS.get(program, {}).get("needs", ()):
        if status.get(need) is not True:
            return f"its page says {need} {status.get(need)}"
    if "bundled" in PROGRAMS.get(program, {}):      # the health it says is the one of the computer and of its other programs
        return None
    known = {plain(p) for p in excused}
    new = [str(p) for p in status.get("problems") or [] if plain(p) not in known]
    if status.get("health") != "ok" and (new or not known):
        return f"it says {status.get('health')}: {'; '.join(new) or 'no reason given'}"
    gone = [c for c in had if c not in (has or ())]
    return f"no picture from {', '.join(gone)}" if gone else None


def plain(problem):
    """A problem without its numbers: `the picture is black (luma p99 3)` stays the same problem with another reading."""
    return re.sub(r"[0-9]+", "N", str(problem))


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


def speaker(program):
    """The program whose page speaks for PROGRAM: itself, or the one that has a library loaded; None when there is none now."""
    if "library" not in PROGRAMS[program]:
        return program
    return next((p for p, about in PROGRAMS.items() if ("target" in about and chosen(p)) or Path(about.get("file", "/none")).exists()), None)


def status_of(program):
    """What the status page of PROGRAM says; None when it does not answer."""
    if "library" in PROGRAMS[program]:
        said = status_of(speaker(program)) if speaker(program) else None
        return {**said, "version": installed(program)} if isinstance(said, dict) else None
    url = PROGRAMS[program]["url"]
    if "LAN" in url:
        url = url.replace("LAN", json.loads(MACHINE.read_text())["addresses"][0])
    return maybe(url + "/api/status")


def chosen(program):
    if "target" not in PROGRAMS[program]:
        return True
    return (Path(HOME) / ".config/systemd/user/default.target.wants" / PROGRAMS[program]["target"]).is_symlink()


def installed(program):
    """The version on the disk: what the program's link names, or what its one file or its status page says."""
    if "library" in PROGRAMS[program]:
        try:
            m = re.search(rb"nstack ([0-9]+\.[0-9]+\.[0-9]+) \([0-9a-f]+\)", Path(PROGRAMS[program]["library"]).read_bytes())
        except OSError:
            return None
        return m.group(1).decode() if m else None
    if "contract" in PROGRAMS[program]:
        m = re.search(r"\b([0-9]+\.[0-9]+\.[0-9]+)", str((status_of(program) or {}).get("version")).removeprefix("v"))
        return m.group(1) if m else None
    file = PROGRAMS[program].get("file")
    if file:
        try:
            said = subprocess.run([file, "--version"], capture_output=True, text=True, timeout=20, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"\b([0-9]+\.[0-9]+\.[0-9]+)", said)
        return m.group(1) if m else "unknown"
    try:
        m = re.fullmatch(rf"{program}-v([0-9.]+)", os.readlink(Path(HOME) / ".local/lib" / program))
    except OSError:
        return None
    return m.group(1) if m else None


def works(program):
    """What PROGRAM has now and must still have after a change: the cameras of the strih, the links of a small program. A
    phone at the intercom's hub is no such link: it comes back under another name, or its owner went home."""
    program = speaker(program)
    if program is None:
        return []
    url = PROGRAMS[program]["url"]
    if program == "vswitcher":
        return [c["camera"] for c in maybe(url + "/api/v1/cameras") or [] if c.get("signal") == "ok"]
    if "target" not in PROGRAMS[program]:
        return [f"its link {x.get('id')}" for x in (status_of(program) or {}).get("links") or []
                if x.get("health") == "ok" and not str(x.get("id")).startswith("phone-")]
    return []


def excused(program):
    """The problems a camera has now: a black picture or a cable that is out is no reason to refuse a version."""
    return (status_of(program) or {}).get("problems") or [] if "target" not in PROGRAMS[program] else []


def no_link(program):
    """A camera with links of which none works sends nothing to anybody."""
    links = (status_of(program) or {}).get("links") or [] if program == "vcapture" else []
    return bool(links) and not any(x.get("health") == "ok" for x in links)


def settle():
    """On a read-only root the work goes on in memory, from what lies on the disk. A camera's root counts as one also
    while it is writable: that is somebody's window, or one of ours that did not close."""
    global STATE, DISK
    camera = (RUN / "work").exists() or any(Path(p["file"]).exists() for p in PROGRAMS.values() if "file" in p)
    if DISK is not None or (not camera and os.access(STATE.parent, os.W_OK)):
        return
    DISK, STATE = STATE, RUN / "work"
    if not STATE.exists():
        new = RUN / ".work"
        shutil.rmtree(new, ignore_errors=True)
        if DISK.exists():
            shutil.copytree(DISK, new, symlinks=True)
        else:
            new.mkdir()
        new.replace(STATE)


def keep(bundle):
    """A copy of STATE to the disk of a read-only root, in one write window; No when it could not be written."""
    if DISK is None:
        return
    try:
        done = rows(bundle, "keep", str(STATE), str(DISK))
    except (subprocess.SubprocessError, OSError) as e:
        raise No(f"the state could not be written to the disk: {type(e).__name__}") from e
    if done.returncode:
        said = done.stdout.strip().splitlines()
        why = next((x for x in said if x.startswith("FAIL")), (said or ["no reason given"])[-1])
        raise No(f"the state could not be written to the disk: {why}")


def flush(state, may_change, box):
    """What the disk does not have yet goes there, and a write window of ours that did not close is closed. It needs no
    network but dcontroller's word, and not even that for the window. The reason it could not, or None."""
    left_open = (RUN / "window").exists()
    if DISK is None or (kept() and not left_open):
        return None
    here = [state.get("bundle"), *(p.get("good") for p in state["programs"].values())]
    bundle = next((STATE / "bundles" / c for c in here if c and (STATE / "bundles" / c).is_dir()), None)
    if bundle is None:
        return None
    try:
        if not left_open:
            ask(may_change, box)
        keep(bundle)
    except NotNow as e:
        log(f"its state is not on the disk yet: {e}")
    except No as e:
        log(str(e))
        return str(e)
    return None


def kept():
    """Whether the disk already says what matters after a cut: what was begun, what is refused, and a way back."""
    if DISK is None:
        return True
    disk, here = (read_json(d / "state.json", {"programs": {}})["programs"] for d in (DISK, STATE))
    return all(lasting(DISK, disk.get(p) or {}, p) == lasting(STATE, mine, p) for p, mine in here.items())


def lasting(state, mine, program):
    """A later bundle with the same version of PROGRAM is the same way back: for it nothing is written to a camera's disk."""
    good = pinned(state / "bundles" / mine["good"], program) if mine.get("good") else None
    return mine.get("trying"), mine.get("refused") or [], good, mine.get("aside")


def rows(bundle, *args, cache=None, limit=None):
    """One call of the rows of BUNDLE. When its time is up everything it started ends with it: an installer left behind
    would go on writing under the way back."""
    env = {**os.environ, "CAMBOX_SELF_MARK": str(RUN / "window"), "CURL_HOME": str(RUN)}
    (RUN / ".curlrc").write_text(f"limit-rate = {RATE}\n")
    for name in PROGRAMS:
        env[f"{shell_name(name)}_RELEASE_CACHE"] = str(cache or STATE / "archives" / name)
    p = subprocess.Popen(["bash", str(bundle / "scripts/mediabox-install-rows.sh"), *args], env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        said, _ = p.communicate(timeout=limit or INSTALL_S)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise
    return subprocess.CompletedProcess(args, p.returncode, said)


def rows_call(bundle, verb, program, box, **how):
    return rows(bundle, verb, program, box, USER, HOME, **how)


def left_alone(bundle, program, box, tried, unjudged=None):
    """(`no` | `waits`, why) when it is not the turn of a small program of this computer, (`aside`, its version on the disk) when
    only its files are, else None. One that a run of ours (TRIED) left down, or with half a unit, is taken all the same: it
    has to come back. So is one that fails on files nobody has seen running yet (UNJUDGED)."""
    try:
        done = rows_call(bundle, "about", program, box)
    except subprocess.SubprocessError as e:
        return "waits", f"its row does not answer: {type(e).__name__}"
    if done.returncode:
        return "waits", (done.stdout.strip().splitlines() or ["its row failed"])[-1]
    kind, _, why = done.stdout.strip().partition("|")
    if kind == "aside":
        m = re.search(r"\b[0-9]+\.[0-9]+\.[0-9]+", why)
        return kind, m.group(0) if m else None
    if kind in ("no", "waits") or (kind and not tried and not (kind in ("down", "unfetched") and unjudged)):
        return "no" if kind in ("no", "absent") else "waits", why
    status = status_of(program) or {}
    if status.get("state") == "off" and "rests" not in PROGRAMS[program]:
        return "waits", "it is switched off"
    if not tried and not unjudged and installed(program) is None:
        return "waits", "it does not say its version"
    return None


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


def prepare(bundle, program, may_change, box):
    """What the row of a small program fetched and proved, whole or not at all. One that is there is proved again: it may
    come from a disk that lost its power."""
    to, bundled = STATE / "archives" / program / f"v{pinned(bundle, program)}", "bundled" in PROGRAMS[program]
    if (bundled or to.is_dir()) and not rows_call(bundle, "kept", program, box).returncode:
        return
    if bundled:
        raise No(f"the bundle {bundle.name[:10]} does not hold {program} whole")
    ask(may_change, box)
    shutil.rmtree(to, ignore_errors=True)
    new = STATE / ".prepare"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    try:
        done = rows_call(bundle, "prepare", program, box, cache=new, limit=PREPARE_S)
        if done.returncode:
            raise No(f"{program} {to.name} did not come: {(done.stdout.strip().splitlines() or ['no reason given'])[-1]}")
        to.parent.mkdir(parents=True, exist_ok=True)
        (new / to.name).replace(to)
    except (subprocess.SubprocessError, OSError) as e:
        raise No(f"{program} {to.name} did not come: {e}") from e
    finally:
        shutil.rmtree(new, ignore_errors=True)


def fetch_archive(bundle, program, may_change, box):
    """The program's archive into the cache, before the hold is taken: the switch itself needs no network."""
    if "contract" in PROGRAMS[program]:
        return prepare(bundle, program, may_change, box)
    want, sha = pinned(bundle, program), pin_value(bundle, program, "sha256", "([0-9a-f]{64})")
    if not sha:
        raise No(f"the pin of {program} names no sha256")
    about = PROGRAMS[program]
    name = about.get("archive", f"{program}-v{want}-linux-amd64.tar.zst")
    to = STATE / "archives" / program / f"v{want}" / name
    if to.exists() and hashlib.sha256(to.read_bytes()).hexdigest() == sha:
        return
    ask(may_change, box)
    part = STATE / ".part"      # not beside it: a folder without its archive would go to a camera's disk and stay so
    try:
        download(f"https://github.com/zbynekdrlik/{about.get('repo', program)}/releases/download/v{want}/{name}", part)
        if hashlib.sha256(part.read_bytes()).hexdigest() != sha:
            raise No(f"the archive of {program} {want} is not the pinned one")
        to.parent.mkdir(parents=True, exist_ok=True)
        part.replace(to)
    except (subprocess.SubprocessError, OSError) as e:
        raise No(f"the archive of {program} {want} did not come: {e}") from e
    finally:
        part.unlink(missing_ok=True)


def found(bundle, program, version):
    """The name of a bundle made of BUNDLE and the library that lies here: the way back also to a version no pin ever named."""
    name, lib = f"{bundle.name}-found", Path(PROGRAMS[program]["library"]).read_bytes()
    archive, new = STATE / "archives" / program / f"v{version}" / Path(PROGRAMS[program]["library"]).name, STATE / ".new"
    archive.parent.mkdir(parents=True, exist_ok=True)
    with archive.open("wb") as f:       # the only copy there is
        f.write(lib)
        f.flush()
        os.fsync(f.fileno())
    shutil.rmtree(new, ignore_errors=True)
    shutil.copytree(bundle, new, symlinks=True, ignore=shutil.ignore_patterns(".sha256", "bin"))    # it is no bundle on offer
    (new / f"scripts/{program}-release.pin").write_text(
        f"{shell_name(program)}_RELEASE_TAG=v{version}\n{shell_name(program)}_LINUX_AMD64_SHA256={hashlib.sha256(lib).hexdigest()}\n")
    shutil.rmtree(STATE / "bundles" / name, ignore_errors=True)
    new.replace(STATE / "bundles" / name)
    return name


def free_or_no(bundle, program, box, aside=False, unjudged=None):
    if "contract" in PROGRAMS[program]:
        kind, why = left_alone(bundle, program, box, None, unjudged) or (None, "it runs again")
        if kind != ("aside" if aside else None):
            raise No(why if kind != "aside" else "it stands aside now")
    if chosen(program):
        off_air()


def off_air():
    """No while a program of this computer is on the air or records."""
    # a camera has none
    for on_air in (p for p, about in PROGRAMS.items() if "target" in about and chosen(p)):
        why = not_free(on_air, http(PROGRAMS[on_air]["url"] + "/api/v1/state", timeout=5))
        if why:
            raise No(why)


def ask(may_change, box):
    """NotNow unless dcontroller plainly says that this computer may change."""
    try:
        answer = http(f"{may_change}/{box}?who={WHO}")      # a running booking of ours is a yes only for the one who says so
    except No as e:
        raise NotNow(str(e)) from e
    if not isinstance(answer, dict) or answer.get("may") is not True:
        why = answer.get("why") if isinstance(answer, dict) else answer
        raise NotNow(f"dcontroller: {why or 'no'}")


def take(may_change, box, what):
    """dcontroller's hold for this computer; No unless it plainly gives one."""
    ask(may_change, box)
    lease = http(f"{may_change}/{box}/take", {"minutes": HOLD_MIN, "who": WHO, "reason": what}).get("lease")
    if not lease:
        raise No("dcontroller gave no hold")
    return lease


def judge(bundle, program, box, before, aside=False):
    """None when the program is well and stays so; the reason otherwise. BEFORE is (works, excused) from before the change.
    One that stands aside is judged by its files; one that came to it only now is not judged (the reason is ASIDE)."""
    want = pinned(bundle, program)
    until, since, rows, was_on = time.monotonic() + WELL_WITHIN_S, None, None, False
    while True:
        if rows is None:    # it hashes the whole release: again only while it finds a fault
            rows = rows_call(bundle, "grade", program, box).stdout.splitlines()
        status = status_of(program)
        state = status.get("state") if isinstance(status, dict) else None
        was_on = was_on or state == "on"
        # a small program that came up and was then switched off by somebody is no sick one: its files are left to judge
        by_hand = "contract" in PROGRAMS[program] and "rests" not in PROGRAMS[program] and was_on and state == "off"
        why = not_well(program, want, status, rows, before[0], works(program), chosen(program) and not by_hand and not aside, before[1])
        now = time.monotonic()
        if why:
            since = None
            if now >= until:
                small = not aside and "contract" in PROGRAMS[program]
                return ASIDE if small and (left_alone(bundle, program, box, None) or ("",))[0] == "aside" else why
            if not_well(program, want, None, rows, chosen=False):
                rows = None
        elif since is None:
            since = now
        elif now - since >= WELL_FOR_S:
            return None
        time.sleep(LOOK_S)


def put(bundle, program, box, before, aside=False):
    """Install PROGRAM from BUNDLE and judge it: None, or why it is not well. It raises nothing: the way back follows."""
    try:
        done = rows_call(bundle, "install", program, box)
        for line in done.stdout.splitlines()[-20:]:
            log(f"  {line}")
        if done.returncode:
            if "contract" in PROGRAMS[program] and UNTOUCHED in done.stdout:
                return UNTOUCHED + ": " + next(x for x in done.stdout.splitlines() if UNTOUCHED in x)
            return f"its installer ended with {done.returncode}"
        return judge(bundle, program, box, before, aside)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as e:
        return f"{type(e).__name__}: {e}"


def switch(bundle, good, program, box, may_change, begin, end, sick=None, aside=False):
    """(result, text) of one switch; result is `done`, `back` (the former version again) or `broken`.

    BEGIN() writes down that a switch has begun, before the first change. A run that dies in between leaves it there, and
    the next one goes back without trying the version again: SICK says why, and there is no BEGIN. With a BEGIN, SICK is what
    was wrong in the first run of files that came during a TEST. END(result) writes the outcome, while the hold lasts.
    ASIDE: only the files change.
    """
    want = pinned(bundle, program)
    if not sick:
        fetch_archive(bundle, program, may_change, box)
    fetch_archive(good, program, may_change, box)
    if not sick:            # a program left half installed may not answer at all
        free_or_no(good, program, box, aside)
    elif not begin and "contract" in PROGRAMS[program] and status_of(program):      # cut off, and one does run: no hurry
        off_air()
    lease = take(may_change, box, f"{program} {want}")
    try:
        before = ([], excused(program))
        why = sick
        if not sick:
            free_or_no(good, program, box, aside)       # again: it may have gone on the air in between
            before = (works(program), excused(program))
        elif begin:
            free_or_no(good, program, box, unjudged=bundle)
        if begin:
            begin()
        if not sick:
            log(f"{program} {want}: installing")
            why = put(bundle, program, box, before, aside)
            if why is None:
                end("done")
                return "done", f"{want} is in place and will be judged when it runs" if aside else f"{want} is well"
            if why == ASIDE:
                end("aside")
                return "done", f"{want} is in place; {ASIDE}"
            if why.startswith(UNTOUCHED):
                end("waits")
                raise No(why)
        log(f"{program} {want} is not well: {why}; back to {pinned(good, program)}")
        worse = put(good, program, box, before, aside)
        if worse == ASIDE:
            worse = None
        # what the former version complains of too is not the fault of the new one: it is tried again, and excused it then
        fault = not (sick and begin and before[1]) or set(before[1]) - set(excused(program))
        end("broken" if worse else "back" if fault else "around")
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
    keep = {p[k] for p in state["programs"].values() for k in ("good", "trying", "aside") if p.get(k)} | {state.get("bundle")}
    for d in (STATE / "bundles").iterdir():
        if d.name not in keep:
            shutil.rmtree(d)
    for name in PROGRAMS:
        mine = state["programs"].get(name) or {}    # its own way back, not what another one's bundle pins for it
        have = {f"v{pinned(STATE / 'bundles' / c, name)}" for c in (state.get("bundle"), mine.get("good"), mine.get("trying"), mine.get("aside")) if c}
        for d in (STATE / "archives" / name).glob("v*"):
            if d.name not in have:
                shutil.rmtree(d)


def renew(bundle, state, may_change, box):
    """This program, its timer and its settings as BUNDLE has them: None when they are so, else what is said of it.

    The new program has to answer a run that only looks first. Its files are renamed into place, so this run goes on in the
    former one, and nothing is restarted. What a look does not show does not stop the computer: the former program stays
    beside the new one and does the run that the new one failed in, see main(). Never while a change of a program is open:
    who began it ends it, and a small program that is down in both versions keeps its change open until it is well.
    """
    if not (bundle / "scripts/mediabox_install.py").exists() or any(p.get("trying") for p in state["programs"].values()):
        return None
    try:
        done = rows(bundle, "self-changes", box)
        if done.returncode:
            return {"result": "waits", "why": "this bundle cannot say whether it is the same"}
        if not done.stdout.strip():
            return None
        ask(may_change, box)
        (RUN / "look.json").unlink(missing_ok=True)
        look = subprocess.run([sys.executable, str(bundle / "scripts/mediabox_install.py"), "--prove", str(bundle)],
                              capture_output=True, text=True, timeout=INSTALL_S, check=False)
        saw = read_json(RUN / "look.json", {}) if not look.returncode else {}
        if saw.get("commit") != bundle.name or not isinstance(saw.get("programs"), dict):
            last = (look.stderr.strip().splitlines() or ["it does not say what it saw"])[-1]
            return {"result": "none", "why": f"the new one does not even look, the former one stays: {last}"}
        done = rows(bundle, "self", box, "renew")
        for line in done.stdout.splitlines()[-20:]:
            log(f"  {line}")
        if done.returncode:
            return {"result": "none", "why": "it could not be written"}
        return {"result": "done", "why": "the next run is the new one"}
    except NotNow as e:
        return {"result": "waits", "why": str(e)}
    except (subprocess.SubprocessError, OSError, ValueError, AttributeError) as e:
        return {"result": "none", "why": f"{type(e).__name__}: {e}"}


def former_goes_on(why):
    """The former program does this run in our place, when there is one and it is not the one that failed."""
    if FAILED in os.environ or not FORMER.exists():
        return
    log(f"this program failed ({why}): the former one goes on")
    sys.stdout.flush()
    os.environ[FAILED] = why
    os.execv(sys.executable, [sys.executable, str(FORMER)])     # the lock ends with this program


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run(look, prove=None):
    """One run; what it did goes to last.json. PROVE is a bundle that is here: the look of a new program, for renew()."""
    say = RUN / ("look.json" if prove else "last.json")
    config = read_json(CONFIG, None)
    if config is None:
        log(f"no {CONFIG}: this computer does not install by itself")
        return 0
    box = json.loads(MACHINE.read_text())["name"]
    settle()
    for d in (STATE / "bundles", STATE / "archives"):
        d.mkdir(parents=True, exist_ok=True)
    state = read_json(STATE / "state.json", {"programs": {}})
    told = {"at": now(), "programs": {}}
    rc, changed = 0, False
    stuck = None if look else flush(state, config["may_change"], box)
    if stuck:
        told["error"], rc = stuck, 1
    try:
        bundle = prove or fetch_bundle(config["bundle"], config["may_change"], box)
    except NotNow as e:
        log(f"waits: {e}")
        told["waits"] = str(e)
        write_json(say, told)
        return rc
    except No as e:
        log(str(e))
        told["error"] = str(e)
        write_json(say, told)
        return 1
    state["bundle"] = told["commit"] = bundle.name
    for program, about in PROGRAMS.items():
        known, aside = state["programs"].get(program) or {}, False
        if "on" in about and (about["on"] == "camera") != (DISK is not None):
            continue
        if "contract" in about:
            alone = left_alone(bundle, program, box, known.get("trying"), known.get("aside"))
            aside = bool(alone) and alone[0] == "aside"
            if alone and not aside:
                if alone[0] == "waits":
                    told["programs"][program] = {"runs": installed(program), "wanted": pinned(bundle, program),
                                                 "result": "waits", "why": alone[1]}
                    log(f"{program}: waits: {alone[1]}")
                continue
        runs = alone[1] if aside else installed(program)
        if runs is None and not ("target" not in about and (known.get("good") or known.get("trying"))):
            continue        # not on this computer; a file that was well here and does not start any more is put back
        mine = state["programs"].setdefault(program, {"good": None, "refused": []})
        want = pinned(bundle, program)
        if "library" in about and not look and mine["good"] is None and want and runs != want:
            try:
                mine["good"] = found(bundle, program, runs)
            except OSError as e:
                log(f"{program}: the file that lies here could not be kept: {e}")
        what, why = step(program, want, runs, bundle.name, mine["good"], mine["refused"])
        tried, unjudged, sick = mine.get("trying"), mine.get("aside"), None
        if tried:
            what, why, sick = "switch", "an installation was cut off", "its installation was cut off"
        elif unjudged and aside and what == "mark":
            what, why = "none", "right, and judged when it runs"
        elif unjudged and not aside and runs in (None, pinned(STATE / "bundles" / unjudged, program)):
            what, why = "judge", f"{pinned(STATE / 'bundles' / unjudged, program)} runs for the first time"

        new = STATE / "bundles" / (tried or (unjudged if what == "judge" else bundle.name))

        def begin(mine=mine, new=new):
            mine["trying"] = new.name
            write_json(STATE / "state.json", state)
            try:
                keep(bundle)
            except No:
                mine["trying"] = None
                raise

        def end(result, program=program, mine=mine, new=new, small="contract" in about, aside=aside):
            """RESULT as switch() gives it; `aside`: in place and not judged; `around`: back, and not to blame."""
            if result != "broken" or not small:     # a small program that is down for now has to come back by the next run
                mine["trying"] = None
            if result != "waits":
                mine.pop("aside", None)
            if mine["trying"] is None:      # what its row noted of this change, see nstack-release.sh
                (RUN / f"{program}.restarted").unlink(missing_ok=True)
            if result in ("done", "aside"):
                mine["aside" if aside or result == "aside" else "good"] = new.name
            elif result not in ("waits", "around"):
                mine["refused"] = sorted({*mine["refused"], pinned(new, program)})
            write_json(STATE / "state.json", state)
            sweep(state)
            try:
                keep(bundle)
            except No as e:     # said at the end of the run, which tries once more
                log(str(e))

        result = "waits" if what == "switch" else "none"
        if not look:
            try:
                if what == "judge":
                    sick = judge(new, program, box, ([], []))
                    if sick == ASIDE:
                        why, result = sick, "waits"
                    elif sick:
                        what, result = "switch", "waits"
                    else:
                        mine["good"], result = new.name, "good"
                        del mine["aside"]
                if what == "mark":
                    fetch_archive(bundle, program, config["may_change"], box)
                    bad = not_well(program, want, status_of(program),
                                   rows_call(bundle, "grade", program, box).stdout.splitlines(), chosen=chosen(program) and not aside,
                                   excused=excused(program))
                    if not bad and no_link(program):
                        bad = "no link of it works"
                    if bad:
                        raise No(f"it runs {want} and is not well, so this is no way back: {bad}")
                    if aside and mine["good"] and pinned(STATE / "bundles" / mine["good"], program) != want:
                        mine["aside"], why = bundle.name, "right, and judged when it runs"      # put there by hand
                    else:
                        mine["good"], result = bundle.name, "good"
                        mine.pop("aside", None)
                elif what == "switch":
                    result, why = switch(new, STATE / "bundles" / mine["good"], program, box, config["may_change"],
                                         None if tried else begin, end, sick, aside)
                    if aside:
                        runs = {"done": want, "back": pinned(STATE / "bundles" / mine["good"], program)}.get(result, runs)
                    rc = rc if result == "done" else 1
            except No as e:
                why = str(e)
        told["programs"][program] = {"runs": runs if aside else installed(program), "wanted": want, "result": result, "why": why}
        log(f"{program}: {result}: {why}")
        if not look:
            write_json(STATE / "state.json", state)
        if result in ("done", "back", "broken"):
            changed = True
            break           # one program in one run: the next one is judged on a computer that has settled
    if not look:
        sweep(state)
        told.pop("error", None)
        stuck = flush(state, config["may_change"], box)
        if stuck:       # the next run tries again; after a cut the computer would go back from a version that is well
            told["error"], rc = stuck, 1
        renewed = None if changed or stuck else renew(bundle, state, config["may_change"], box)
        if not renewed and FAILED in os.environ:
            renewed = {"result": "none", "why": f"the new one failed, the former one did this run: {os.environ[FAILED]}"}
        if renewed:
            told["updater"] = renewed
            log(f"this program: {renewed['result']}: {renewed['why']}")
            rc = 1 if renewed["result"] == "none" else rc
    write_json(say, told)
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--look", action="store_true")
    ap.add_argument("--prove", type=Path, metavar="BUNDLE", help="look at BUNDLE and say it in look.json; called by a run, which holds the lock")
    args = ap.parse_args(argv)
    RUN.mkdir(parents=True, exist_ok=True)
    if args.prove:
        return run(True, args.prove)
    with open(RUN / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another run is going on")
            return 0
        if args.look:
            return run(True)
        begun = RUN / "begun"       # in memory: a power cut is no fault of this program
        if begun.exists():
            former_goes_on("its last run was ended from outside")
        begun.touch()
        try:
            rc = run(False)
        except Exception as e:
            traceback.print_exc()
            former_goes_on(f"{type(e).__name__}: {e}")
            raise
        begun.unlink()
        return rc


if __name__ == "__main__":
    sys.exit(main())
