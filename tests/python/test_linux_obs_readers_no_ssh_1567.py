"""issue 1567 -- the four standing dev1 readers never log in to a Linux OBS box.

frozen-input (the stream and the strih instance), obs-session and the dantesync half of fleet-parity used
to open an ssh session on stream-snv and strih-snv every few minutes. They read the box's own :8899
snapshot now. Every test runs the REAL watchdog with fake `ssh` / `sshpass` / `curl` first on PATH: any
login to one of the two boxes fails the test, also when :8899 is down or its snapshot is stale (there is
no ssh fallback: that pass is UNKNOWN, logged, and pages nothing).
"""
import json
import os
import pathlib
import re
import subprocess

import pytest

# issue 1584: the boxes' addresses are read from their facts (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV as STREAM, STRIH_SNV as STRIH

_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = _ROOT / "scripts"
GATE = SCRIPTS / "dantesync-version-gate.sh"
PIN = re.search(r'DANTESYNC_VERSION_PIN="\$\{DANTESYNC_VERSION_PIN:-([0-9.]+)\}"', GATE.read_text()).group(1)
BOXES = {STRIH: "strih-snv", STREAM: "stream-snv"}

_KEEP = ("HOME", "PATH", "LANG", "LC_ALL", "TMPDIR")

# every remote shell is logged by its target; a Linux OBS box never answers, every other node reports the pin
REMOTE = r"""#!/usr/bin/env bash
t=""
for a in "$@"; do case "$a" in *@*) t="${a##*@}"; break ;; esac; done
printf '%s %s\n' "${0##*/}" "$t" >> "$STUB/remote.log"
case "$t" in __STRIH__|__STREAM__|"") exit 255 ;; esac
echo "dsync __PIN__"
"""

CURL = r"""#!/usr/bin/env bash
for u; do :; done
printf '%s\n' "$u" >> "$STUB/curl.log"
h="${u#http://}"; h="${h%%[:/]*}"
[ -f "$STUB/$h.json" ] || exit 22     # down, or the 503 of a stale snapshot under curl -f
cat "$STUB/$h.json"
"""

NOTIFY = """import os, sys
with open(os.environ["STUB"] + "/notify.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
"""


def _exe(path, body):
    path.write_text(body)
    path.chmod(0o755)
    return path


def _audit(name, n):
    return f"12:00:00.000: genlock-fifo audit '{name}': received={n} consumed=1 locked=1"


class Rig:
    def __init__(self, tmp):
        self.dir = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        remote = REMOTE.replace("__STRIH__", STRIH).replace("__STREAM__", STREAM).replace("__PIN__", PIN)
        for n in ("ssh", "sshpass"):
            _exe(self.bin / n, remote)
        _exe(self.bin / "curl", CURL)
        for n in ("dsync", "dantesync"):
            _exe(self.bin / n, f"#!/bin/sh\necho 'dsync {PIN}'\n")
        self.ws = tmp / "p2"
        self.ws.mkdir()
        (self.ws / "obs_phase2.py").write_text("import sys\nsys.exit(0)\n")
        self.notify = tmp / "notify.py"
        self.notify.write_text(NOTIFY)
        self.no = _exe(tmp / "no", "#!/bin/sh\nexit 1\n")
        self.epoch = 1000

    def serve(self, ip, received=None, svc="active", dsync=f"dsync {PIN}", age=3, epoch=None, **extra):
        self.epoch += 300
        body = {"genlock_build_sha": "fd25d1d30f3382cc", "strih_obs_service": svc,
                "dsync_version_output": dsync, "snapshot_age_s": str(age),
                "snapshot_epoch": f"{epoch or self.epoch}.000", **extra}
        if received is not None:
            body["genlock_audit_lines"] = [_audit(k, v) for k, v in received.items()]
        (self.dir / f"{ip}.json").write_text(json.dumps({k: v for k, v in body.items() if v}, indent=2))

    def down(self, ip):
        (self.dir / f"{ip}.json").unlink(missing_ok=True)

    def run(self, script, *args, **env):
        e = {k: v for k, v in os.environ.items() if k in _KEEP}
        e.update({"PATH": f"{self.bin}:{os.environ['PATH']}", "STUB": str(self.dir),
                  "AIRULESET_NOTIFY": str(self.notify), "XDG_RUNTIME_DIR": str(self.dir),
                  "FROZEN_INPUT_ALERT_CONFIRM_THRESHOLD": "1",
                  "OBS_SESSION_OBS_PHASE2_DIR": str(self.ws),
                  # the traveling boxes are away and nothing reaches the live rig
                  "OBS_FLEET_STATUS_PROBE_CMD": str(self.no), "OBS_FLEET_RESOLVE_CMD": str(self.no),
                  "OBS_FLEET_IDENTITY_CMD": str(self.no), "FLEET_PARITY_BUSY_CMD": str(self.no),
                  "FLEET_PARITY_DSYNC_UPGRADE_CMD": str(self.no), "RIG_LEASE_DIR": str(self.dir / "lease"),
                  "DANTESYNC_FLEET_CRED_FILE": str(self.dir / "none.env"),
                  "DANTESYNC_TRAY_EXPECTED_SHA": "a" * 64, "DANTESYNC_NEWEST_RELEASE": PIN})
        e.update(env)
        r = subprocess.run(["bash", str(SCRIPTS / script), *args], capture_output=True, text=True, env=e,
                           timeout=180, cwd=str(_ROOT))
        assert r.returncode == 0, r.stdout + r.stderr
        return r

    def _log(self, name):
        p = self.dir / name
        return p.read_text().splitlines() if p.exists() else []

    def logins(self):
        return [ln for ln in self._log("remote.log") if ln.split()[-1] in BOXES]

    def pages(self):
        return self._log("notify.log")


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


FROZEN = "frozen-input-alert-watchdog.sh"
STREAM_ROLE = {"FROZEN_INPUT_RECEIVER": f"stream|{STREAM}", "FROZEN_INPUT_SOURCES": "IN"}
STRIH_ROLE = {"FROZEN_INPUT_RECEIVER": f"strih|{STRIH}", "FROZEN_INPUT_ENUMERATE": "1"}
READERS = {
    "frozen-input stream": (FROZEN, STREAM_ROLE),
    "frozen-input strih": (FROZEN, STRIH_ROLE),
    "obs-session": ("obs-session-watchdog.sh", {}),
    "fleet-parity": ("fleet-parity-alert-watchdog.sh", {}),
}


@pytest.mark.parametrize("mode", ["up", "down", "stale", "old server"])
@pytest.mark.parametrize("reader", sorted(READERS))
def test_no_reader_ever_logs_in_to_a_linux_obs_box(rig, reader, mode):
    script, env = READERS[reader]
    for ip in BOXES:
        if mode == "up":
            rig.serve(ip, {"IN": 5, "NDI cam3": 7})
        elif mode == "stale":
            rig.serve(ip, {"IN": 5, "NDI cam3": 7}, age=181)
        elif mode == "old server":   # a tree without the new facets: UNKNOWN too, never a login
            rig.serve(ip, None, svc="", dsync="")
    for _ in range(3):
        r = rig.run(script, **env)
    assert rig.logins() == [], r.stderr
    assert any(ip in u for u in rig._log("curl.log") for ip in BOXES), "the reader asked :8899"
    assert rig.pages() == [], "no data is never a page here"
    if mode != "up":
        assert "UNKNOWN" in r.stderr, r.stderr


# --- each reader still decides what it decided over ssh ------------------------------------------

def test_the_frozen_input_stream_role_pages_a_stuck_counter(rig):
    rig.serve(STREAM, {"IN": 5})
    rig.run(FROZEN, **STREAM_ROLE)
    rig.serve(STREAM, {"IN": 9})
    r = rig.run(FROZEN, **STREAM_ROLE)
    assert "prev=5 curr=9 live=1 sender_reachable=1 -> ADVANCING" in r.stderr, r.stderr
    rig.serve(STREAM, {"IN": 9})
    r = rig.run(FROZEN, **STREAM_ROLE)
    assert "-> FROZEN" in r.stderr
    assert any("frozen-input-stream-IN" in p for p in rig.pages())


def test_one_snapshot_read_twice_is_not_a_frozen_input(rig):
    rig.serve(STREAM, {"IN": 5}, epoch=7777)
    rig.run(FROZEN, **STREAM_ROLE)
    r = rig.run(FROZEN, **STREAM_ROLE)
    assert "same snapshot" in r.stderr and "-> UNKNOWN" in r.stderr, r.stderr
    assert rig.pages() == []


def test_the_frozen_input_strih_role_enumerates_and_reads_from_one_request(rig):
    rig.serve(STRIH, {"NDI cam3": 7})
    r = rig.run(FROZEN, **STRIH_ROLE)
    assert "enumerated 1 cambox source(s) on strih: NDI cam3" in r.stderr, r.stderr
    assert "'NDI cam3' on strih: prev=<none> curr=7 " in r.stderr
    assert len([u for u in rig._log("curl.log") if STRIH in u]) == 1


def test_a_blind_frozen_input_tap_still_warns(rig):
    for _ in range(2):
        rig.run(FROZEN, FROZEN_INPUT_TAP_BROKEN_THRESHOLD="2", **STREAM_ROLE)
    assert any("frozen-input-tap-stream-IN" in p for p in rig.pages())


def test_the_obs_session_reader_pages_an_obs_outside_its_unit(rig):
    rig.serve(STRIH)
    rig.serve(STREAM, svc="inactive")
    for _ in range(2):
        r = rig.run("obs-session-watchdog.sh")
    assert "systemctl --user is-active -> inactive" in r.stderr, r.stderr
    assert [p for p in rig.pages() if "obs-session-stream-snv" in p] and len(rig.pages()) == 1


def test_fleet_parity_reads_the_dsync_version_and_still_sees_a_drift(rig):
    rig.serve(STRIH)
    rig.serve(STREAM, dsync="dsync 0.0.1")
    r = rig.run("fleet-parity-alert-watchdog.sh", "--dry-run", FLEET_PARITY_DANTESYNC_CATCHUP="0")
    assert "gate rc=20 drift=stream-snv=0.0.1" in r.stderr, r.stderr
    assert rig.logins() == []


def test_the_gate_run_by_hand_keeps_its_ssh_read(rig):
    """The E2E gate (recording-e2e.sh) reads the version the box runs NOW, over ssh as before."""
    e = {k: v for k, v in os.environ.items() if k in _KEEP}
    e.update(PATH=f"{rig.bin}:{os.environ['PATH']}", STUB=str(rig.dir), DANTESYNC_NEWEST_RELEASE=PIN,
             DANTESYNC_TRAY_EXPECTED_SHA="a" * 64)
    rig.serve(STREAM)
    r = subprocess.run(["bash", str(GATE), "--linux", f"stream-snv=newlevel@{STREAM}"], capture_output=True,
                       text=True, env=e, timeout=60, cwd=str(_ROOT))
    assert r.returncode == 11, r.stdout + r.stderr
    assert rig.logins() and rig._log("curl.log") == []
