"""issue 1567 -- a standing job never gains a login on a rig box unnoticed.

29.11.2026: dev1's watchdogs opened about one ssh session a minute on each OBS box, and dstack traced lost
Dante packets to the logins. A state is read from the box's own HTTP page (:8899, :8896) instead. This list
is every ssh call left in a job that a timer of this repo starts, with the lib files it sources. A new call
fails here: read the state over HTTP, or add the call with its reason. A removed call must leave the list too.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
CALL = re.compile(r"\bsshpass +(?:-p|-e)\b|[\"']sshpass[\"'], *[\"']-[pe]")
SCRIPT = re.compile(r"scripts/((?:[\w-]+/)*[\w.-]+\.(?:sh|py))")
SOURCED = re.compile(r"^\s*(?:\.|source)\s+[^#\n]*?((?:lib/)?[\w.-]+\.sh)\b", re.M)

# file -> (ssh calls, why the login stays)
ALLOWED = {
    "asio-starve-alert-watchdog.sh": (1, "a Windows OBS box has no log page; the watchdog is off on the Linux rig"),
    "bundle-state-alert-watchdog.sh": (1, "a repair: restarts the :8899 server that does not answer"),
    "cam-disk-guard.sh": (1, "a repair: frees a camera's disk; never an OBS box"),
    "frozen-input-alert-watchdog.sh": (1, "the Windows branch only; a Linux OBS box is read over :8899"),
    "grabber-stuck-alert-watchdog.sh": (1, "a camera's grabber state and its reset; never an OBS box"),
    "imag-obs-alert-watchdog.sh": (3, "the imag notebook, away; its state and the OBS restart"),
    "imag-power-envelope-alert-watchdog.sh": (3, "the imag notebook, away; its power readings"),
    "measurement-audio-alert-watchdog.sh": (1, "cam2's test/event mode; never an OBS box"),
    "mv-fps-alert-watchdog.sh": (2, "off on the Linux rig; still to move to :8899 before it is turned on"),
    "optical-chain-alert-watchdog.sh": (1, "a camera's grabber and picture; never an OBS box"),
    "rig-restore-watchdog.sh": (1, "a repair: puts a camera back after a dead E2E run"),
    "splitter-port-alert-watchdog.sh": (2, "the cameras' grabber states and cam2's mode; never an OBS box"),
    "lib/avsync-heartbeat.sh": (1, "the measurement's heartbeat where it does not run on dev1; still to move to HTTP"),
    "lib/avsync-production.sh": (1, "cam2's test/event mode; never an OBS box"),
    "lib/mv-reverify-escalate.sh": (2, "the painter wait and the OBS restart of the E2E; no standing job calls the two"),
    "lib/obs-fleet.sh": (1, "a box's identity where its address changed; the standing readers do not call it"),
    "lib/stream-box.sh": (3, "the E2E's and the deploy's commands and copies on the stream box"),
    "lib/strih-log-read.sh": (1, "the E2E's log read; the standing readers take :8899"),
    "lib/strih-platform.sh": (1, "the E2E's unit probe; obs-session takes the word from :8899"),
    "lib/win-ssh-exec.sh": (5, "the E2E's and the deploy's commands and copies on a Windows box"),
}


def _code(path):
    return "\n".join(x for x in path.read_text().splitlines() if not x.lstrip().startswith("#"))


def _standing_files():
    """The scripts the timers start, plus every lib they source, at any depth."""
    todo = set()
    for timer in (REPO / "systemd").glob("*.timer"):
        unit = timer.with_suffix(".service")
        if unit.exists():
            starts = [x for x in unit.read_text().splitlines() if x.startswith("Exec")]
            todo |= {SCRIPTS / m for m in SCRIPT.findall("\n".join(starts))}
    seen = set()
    while todo:
        path = todo.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for name in SOURCED.findall(_code(path)):
            base = name.split("/")[-1]
            todo |= {p for p in (SCRIPTS / "lib" / base, SCRIPTS / base) if p.is_file()}
    return seen


def _calls():
    found = {p.relative_to(SCRIPTS).as_posix(): len(CALL.findall(_code(p))) for p in _standing_files()}
    return {name: n for name, n in found.items() if n}


def test_the_walk_sees_the_standing_jobs():
    names = {p.relative_to(SCRIPTS).as_posix() for p in _standing_files()}
    assert {"frozen-input-alert-watchdog.sh", "fleet-parity-alert-watchdog.sh", "lib/watchdog-common.sh"} <= names
    assert len(names) > 40, len(names)


def test_no_standing_job_gains_an_ssh_call():
    assert _calls() == {name: n for name, (n, _why) in ALLOWED.items()}


def test_every_call_that_stays_has_its_reason():
    assert all(len(why) > 20 for _n, why in ALLOWED.values())
