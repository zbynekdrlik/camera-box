"""issue 1417: setup-strih step 16f installs strih-tally, verify-strih item 42 grades it.

Issue 1599: the service, its units and the firmware are the pinned tally release's (the units' own
content is the tally project's, tested there); a fake release is served from file://
(tests/python/tally_release_fake_1599.py). Pinned here:
  * `strih_tally_install` (scripts/lib/strih-tally.sh): packages only when missing, the release's two
    python files + both units (the template's User= filled) + the default file (STRIH_TALLY_IP = the
    box's STRIH_IP) written only when they differ, daemon-reload only after a write, try-restart of a
    running unit whose files changed, then enable --now (or start, once enabled) -- tally is
    production function, not enable-only; a release that cannot be read fails before any write;
  * `strih_tally_grade_rows` (7 rows): units + files against the release, :9240 /state with
    obs_connected, atemrpi.local resolving to exactly this box, the firmware against the pin, the
    light list, the service's program scene equal to the strih OBS's own, and (issue 1606, tally
    v0.1.1) the rig-service contract v2 on :9247: contract 2, a state, this box's machine; a service
    switched OFF through the contract is a NOTE and so are the :9240 rows it stops by design;
  * the role gate (16f = the strih role only) and the setup / verify wiring within the line budget.

Every bash run sources the libs under the caller's `set -euo pipefail`; values reach bash as
ARGUMENTS, never inside the script text. Fake dpkg-query / apt-get / systemctl / resolver / OBS
reader; a real local HTTP server for /state. No root, no rig.
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tally_release_fake_1599 import IMAGES, SERVICE, fake_release_env, served
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STRIH_SNV as STRIH  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "strih-tally.sh"
SESSION = SCRIPTS / "lib" / "strih-session-apps.sh"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
ROLE = SCRIPTS / "lib" / "obs-box-role.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
USER = "operator1"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_LX_DANTESYNC_ROLE", "STRIH_BOXES_DIR", "OBS_FLEET",
         "CAMBOX_TALLY_WIFI_SSID", "CAMBOX_TALLY_WIFI_PASSWORD", "CAMBOX_TALLY_WIFI_OTA",
         "TALLY_RELEASE_PIN_FILE", "TALLY_RELEASE_URL", "TALLY_RELEASE_CACHE")

_FAKE_DPKG = """#!/bin/bash
pkg="${@: -1}"
grep -qxF "$pkg" "$FAKE_STATE/installed" 2>/dev/null && printf 'install ok installed' || true
"""
_FAKE_APT = """#!/bin/bash
echo "apt-get $*" >> "$FAKE_STATE/calls"
[ -e "$FAKE_STATE/apt-fails" ] && exit 100
for a in "$@"; do case "$a" in -*|install) ;; *) echo "$a" >> "$FAKE_STATE/installed" ;; esac; done
"""
_FAKE_SYSTEMCTL = """#!/bin/bash
echo "systemctl $*" >> "$FAKE_STATE/calls"
case "$1" in
  enable)
    shift; [ "$1" = --now ] && { now=1; shift; }
    for u in "$@"; do touch "$FAKE_STATE/enabled-$u"; [ -n "${now:-}" ] && touch "$FAKE_STATE/active-$u"; done ;;
  start)
    shift; for u in "$@"; do touch "$FAKE_STATE/active-$u"; done ;;
  is-enabled)
    if [ -e "$FAKE_STATE/enabled-$2" ]; then echo enabled; else echo disabled; exit 1; fi ;;
  is-active)
    if [ -e "$FAKE_STATE/active-$2" ]; then echo active; else echo inactive; exit 3; fi ;;
esac
exit 0
"""
_FAKE_PYTHON = """#!/bin/bash
echo "python $*" >> "$FAKE_STATE/calls"
[ -e "$FAKE_STATE/python-fails" ] && exit 1
exit 0
"""
_FAKE_RESOLVE = """#!/bin/bash
cat "$FAKE_STATE/resolve" 2>/dev/null || true
"""
_FAKE_OBS_PROGRAM = """#!/bin/bash
cat "$FAKE_STATE/obs-program" 2>/dev/null || true
"""


def _write_exec(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


class _StateHandler(http.server.BaseHTTPRequestHandler):
    body = b"{}"

    def do_GET(self):  # noqa: N802 -- http.server API
        if self.path != "/state":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, *args):  # quiet
        return


class _ContractHandler(_StateHandler):
    """issue 1606: the contract API's GET /api/status on its own port (:9247 on a box)."""

    def do_GET(self):  # noqa: N802 -- http.server API
        if self.path != "/api/status":
            self.send_error(404)
            return
        if getattr(self.server, "code", 200) != 200:     # review: an HTTP error answer
            self.send_error(self.server.code)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.server.body)


def _identity(box):
    """BOX's machine as scripts/mediabox_manifest.py writes it (issue 1602), read independently."""
    out = subprocess.run([sys.executable, "-I", str(SCRIPTS / "mediabox_manifest.py"), "--box", box, "--print",
                          "machine"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _flags(box):
    """The machine options the installer must append to the unit's ExecStart (issue 1606)."""
    ident = _identity(box)
    return " ".join(["--machine-name", ident["name"], *(w for a in ident["addresses"]
                                                         for w in ("--machine-address", a))])


def _unit(box="strih-snv", user=USER):
    """The strih-tally unit the installer renders from the fake release's template."""
    tpl = SERVICE["systemd/strih-tally.service.in"].replace("User=@USER@", "User=%s" % user)
    return "".join(ln + (" " + _flags(box) if ln.startswith("ExecStart=") else "") + "\n"
                   for ln in tpl.splitlines())


class Box:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.state = tmp_path / "state"
        self.state.mkdir()
        (self.state / "installed").write_text("python3-websockets\npython3-websocket\navahi-utils\n")
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        _write_exec(self.bin / "dpkg-query", _FAKE_DPKG)
        _write_exec(self.bin / "apt-get", _FAKE_APT)
        self.systemctl = _write_exec(tmp_path / "fake-systemctl", _FAKE_SYSTEMCTL)
        self.python = _write_exec(tmp_path / "fake-python", _FAKE_PYTHON)
        self.resolver = _write_exec(tmp_path / "fake-resolve", _FAKE_RESOLVE)
        self.obs_reader = _write_exec(tmp_path / "fake-obs-program", _FAKE_OBS_PROGRAM)
        self.prefix = tmp_path / "prefix"
        self.units = tmp_path / "units"
        self.units.mkdir()
        self.default = tmp_path / "default" / "strih-tally"
        self.fwroot = tmp_path / "fwroot"                 # issue 1578 v3: firmware dir + conf prefix
        self.release = fake_release_env(tmp_path)         # issue 1599: the pinned tally release (fake)
        self.extra = {}
        self.server = None
        self.state_url = "http://127.0.0.1:%d/state" % _closed_port()
        self.contract_server = None
        self.contract_url = "http://127.0.0.1:%d/api/status" % _closed_port()

    def serve_state(self, payload):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StateHandler)
        srv.body = json.dumps(payload).encode()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.server = srv
        self.state_url = "http://127.0.0.1:%d/state" % srv.server_address[1]

    def serve_contract(self, payload, code=200):
        """issue 1606: the :9247 contract status (replaces a running one); CODE != 200 answers that error."""
        self.close_contract()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ContractHandler)
        srv.body = json.dumps(payload).encode()
        srv.code = code
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.contract_server = srv
        self.contract_url = "http://127.0.0.1:%d/api/status" % srv.server_address[1]

    def close_contract(self):
        if self.contract_server is not None:
            self.contract_server.shutdown()
            self.contract_server.server_close()
            self.contract_server = None

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        self.close_contract()

    def env(self):
        e = {k: v for k, v in os.environ.items() if k not in LEAKY}
        e.update({
            "PATH": "%s:%s" % (self.bin, e["PATH"]),
            "FAKE_STATE": str(self.state),
            "STRIH_TALLY_PREFIX": str(self.prefix),
            "STRIH_TALLY_UNIT_DIR": str(self.units),
            "STRIH_TALLY_DEFAULT_FILE": str(self.default),
            "STRIH_TALLY_SYSTEMCTL": str(self.systemctl),
            "STRIH_TALLY_PYTHON": str(self.python),
            "STRIH_TALLY_STATE_URL": self.state_url,
            "STRIH_TALLY_CONTRACT_URL": self.contract_url,
            "STRIH_TALLY_RESOLVE_CMD": "%s -4 -n atemrpi.local" % self.resolver,
            "STRIH_TALLY_OBS_PROGRAM_CMD": str(self.obs_reader),
            "STRIH_TALLY_RETRY_SLEEP": "0",
            "STRIH_TALLY_FW_ROOT": str(self.fwroot),
            "STRIH_TALLY_FW_OWNER": __import__("pwd").getpwuid(os.getuid()).pw_name,
        })
        e.update(self.release)
        e.update(self.extra)
        return e

    def run(self, func, *args, box="strih-snv", repo=REPO):
        script = ('set -euo pipefail\n. "$1"\n. "$2"\nstrih_box_load "$3"\n. "$4"\n'
                  'func="$5"; shift 5\n"$func" "$@"\n')
        return subprocess.run(["bash", "-c", script, "harness", str(SESSION), str(FACTS), box, str(LIB),
                               func, *args], capture_output=True, text=True, env=self.env(), timeout=60)

    def install(self, repo=REPO, box="strih-snv"):
        return self.run("strih_tally_install", str(repo), USER, box=box)

    def rows(self, box="strih-snv"):
        r = self.run("strih_tally_grade_rows", str(REPO), USER, box=box)
        assert r.returncode == 0, r.stderr
        return [ln.split("|", 1) for ln in r.stdout.splitlines() if ln]

    def calls(self):
        p = self.state / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def reset_calls(self):
        (self.state / "calls").write_text("")


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    yield b
    b.close()


def _healthy(box):
    assert box.install().returncode == 0
    box.serve_state({"pgm": 3, "pvw": 5, "program_scene": "Cam 3", "preview_scene": "Cam 5",
                     "studio_mode": True, "obs_connected": True, "camera_inputs": 7,
                     "tallies": ["10.77.9.50 ESP-3"],
                     "lights": [{"name": "ESP-3", "ip": "10.77.9.50", "id": 3, "src": "dip", "fw": 3}],
                     "duplicate_ids": {}})
    (box.state / "resolve").write_text(f"atemrpi.local\t{STRIH}\n")
    (box.state / "obs-program").write_text("Cam 3\n")
    box.serve_contract(_contract())


def _contract(state="on", **kw):
    """issue 1606: strih-snv's contract status as tally v0.1.1 answers it on :9247."""
    ident = _identity("strih-snv")
    body = {"app": "strih-tally", "health": "ok", "contract": 2, "state": state, "switchable": True,
            "machine": {"name": ident["name"], "addresses": ident["addresses"]}}
    body.update(kw)
    return body


# --- setup-strih step 16f -----------------------------------------------------------------------------

def test_a_first_install_writes_everything_reloads_and_starts_both_units(box):
    r = box.install()
    assert r.returncode == 0, r.stderr
    # issue 1606: rig_contract.py lands flat beside strih_tally.py, which imports it
    for name in ("strih_tally.py", "strih_tally_decision.py", "rig_contract.py"):
        assert (box.prefix / name).read_text() == SERVICE["scripts/" + name]
        assert oct((box.prefix / name).stat().st_mode & 0o777) == "0o644"
    unit = (box.units / "strih-tally.service").read_text()
    assert unit == _unit()
    assert (box.units / "strih-tally-mdns.service").read_text() == SERVICE["systemd/strih-tally-mdns.service"]
    assert "the tally release v9.9.9" in r.stdout
    assert box.default.read_text() == f"STRIH_TALLY_IP={STRIH}\n"
    calls = box.calls()
    assert "systemctl daemon-reload" in calls
    assert "systemctl enable --now strih-tally.service strih-tally-mdns.service" in calls
    assert calls.index("systemctl daemon-reload") < calls.index(
        "systemctl enable --now strih-tally.service strih-tally-mdns.service")
    assert not any(c.startswith("apt-get") for c in calls)
    assert r.stdout.count("written") == 6


def test_strih_pp_gets_its_own_ip(box):
    assert box.install(box="strih-pp").returncode == 0
    assert box.default.read_text() == "STRIH_TALLY_IP=10.77.8.202\n"
    # issue 1606: and its own machine on the unit
    assert (box.units / "strih-tally.service").read_text() == _unit("strih-pp")


def test_the_unit_names_the_machine_mediabox_will_name(box):
    """issue 1606: the ExecStart carries the box's mediabox identity (scripts/mediabox_manifest.py), the
    same name and addresses /etc/mediabox/machine.json will hold, the fixed Dante address included."""
    assert box.install().returncode == 0
    ident = _identity("strih-snv")
    exec_line = [ln for ln in (box.units / "strih-tally.service").read_text().splitlines()
                 if ln.startswith("ExecStart=")]
    assert len(exec_line) == 1
    words = exec_line[0].split()
    assert words[words.index("--machine-name") + 1] == "strih-snv" == ident["name"]
    assert [words[i + 1] for i, w in enumerate(words) if w == "--machine-address"] == ident["addresses"]
    assert STRIH in ident["addresses"]


def test_a_template_that_names_the_machine_itself_is_refused_before_any_unit_write(box, tmp_path):
    box.release = fake_release_env(tmp_path, version="9.9.10", name="self-naming", service={
        "systemd/strih-tally.service.in": SERVICE["systemd/strih-tally.service.in"].replace(
            "--port 9240", "--port 9240 --machine-name other")})
    r = box.install()
    assert r.returncode != 0
    assert "sets --machine-name itself" in r.stderr
    assert not (box.units / "strih-tally.service").exists()


def test_a_box_without_a_machine_identity_fails_the_install(box):
    box.extra = {"TALLY_MACHINE_MANIFEST": str(box.tmp / "no-such-generator.py")}
    r = box.install()
    assert r.returncode != 0
    assert "no machine identity for 'strih-snv'" in r.stderr
    assert not (box.units / "strih-tally.service").exists()


def test_a_second_install_writes_nothing_and_does_not_reload(box):
    assert box.install().returncode == 0
    box.reset_calls()
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert "written" not in r.stdout
    calls = box.calls()
    assert "systemctl daemon-reload" not in calls
    assert not any(c.startswith("systemctl try-restart") for c in calls)
    assert not any(c.startswith("systemctl enable") for c in calls)
    assert "systemctl start strih-tally.service strih-tally-mdns.service" in calls


def test_a_changed_service_file_restarts_only_the_tally_unit(box, tmp_path):
    assert box.install().returncode == 0
    # the next pin: a release whose strih_tally.py changed
    box.release = fake_release_env(tmp_path, version="9.9.10", name="next-release",
                                   service={"scripts/strih_tally.py": SERVICE["scripts/strih_tally.py"] + "# changed\n"})
    box.reset_calls()
    r = box.install()
    assert r.returncode == 0, r.stderr
    calls = box.calls()
    assert "systemctl daemon-reload" in calls
    assert "systemctl try-restart strih-tally.service" in calls
    assert calls.index("systemctl daemon-reload") < calls.index("systemctl try-restart strih-tally.service")
    assert (box.prefix / "strih_tally.py").read_text().endswith("# changed\n")


def test_a_release_that_cannot_be_read_fails_before_any_write(box):
    shutil.rmtree(served(box.release))
    r = box.install()
    assert r.returncode != 0
    assert "the pinned tally release could not be read" in r.stderr and "never another build" in r.stderr
    assert not (box.units / "strih-tally.service").exists() and not box.prefix.exists()
    assert box.calls() == []


def test_missing_packages_are_installed_and_an_apt_failure_fails_the_step(box):
    (box.state / "installed").write_text("")
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert any(c.startswith("apt-get install -y") and "python3-websockets" in c and "avahi-utils" in c
               and "python3-websocket " in c + " " for c in box.calls())
    (box.state / "installed").write_text("")
    (box.state / "apt-fails").write_text("")
    r = box.install()
    assert r.returncode != 0
    assert "apt-get install" in r.stderr


def test_a_python_that_cannot_import_websockets_fails_before_any_write(box):
    (box.state / "python-fails").write_text("")
    r = box.install()
    assert r.returncode != 0
    assert "websockets" in r.stderr
    assert not (box.units / "strih-tally.service").exists()


# --- verify-strih item 42 -----------------------------------------------------------------------------

def test_a_healthy_box_grades_seven_ok_rows(box):
    _healthy(box)
    rows = box.rows()
    assert [r[0] for r in rows] == ["OK"] * 7, rows
    assert [r[1].split(")")[0] + ")" for r in rows] == [
        "(tally-units)", "(tally-port)", "(tally-mdns)", "(tally-firmware)", "(tally-lights)", "(tally-obs)",
        "(tally-contract)"]
    assert "ESP-3 id=3 fw=3 dip" in rows[4][1]
    assert "contract 2, state on, machine strih-snv" in rows[6][1], rows[6]
    assert box.run("strih_tally_row_count").stdout == "7"


def test_units_not_running_or_drifted_files_fail(box):
    _healthy(box)
    (box.state / "active-strih-tally-mdns.service").unlink()
    rows = dict((r[1].split(")")[0] + ")", r[0]) for r in box.rows())
    assert rows["(tally-units)"] == "FAIL"
    (box.state / "active-strih-tally-mdns.service").write_text("")
    (box.prefix / "strih_tally.py").write_text("# drifted\n")
    rows = box.rows()
    assert rows[0][0] == "FAIL" and "strih_tally.py=differs" in rows[0][1]
    # issue 1606: the contract module is graded like the service files
    (box.prefix / "strih_tally.py").write_text(SERVICE["scripts/strih_tally.py"])
    (box.prefix / "rig_contract.py").unlink()
    rows = box.rows()
    assert rows[0][0] == "FAIL" and "rig_contract.py=absent" in rows[0][1], rows[0]


def test_files_off_the_pin_or_an_unreadable_release_fail_the_units_row(box, tmp_path):
    _healthy(box)
    rows = box.rows()
    assert rows[0][0] == "OK" and "the tally release v9.9.9" in rows[0][1], rows[0]
    # the pin moves on: the box still runs the old release's files
    box.release = fake_release_env(tmp_path, version="9.9.10", name="next-release",
                                   service={"systemd/strih-tally-mdns.service": "[Service]\n# changed\n"})
    rows = box.rows()
    assert rows[0][0] == "FAIL" and "strih-tally-mdns.service=differs" in rows[0][1], rows[0]
    shutil.rmtree(served(box.release))
    shutil.rmtree(box.release["TALLY_RELEASE_CACHE"])          # nor in the tree's cache: unreadable
    rows = box.rows()
    assert len(rows) == 7
    assert rows[0][0] == "FAIL" and "release-unreadable" in rows[0][1], rows[0]


@pytest.mark.parametrize("resolved, word", [
    ("atemrpi.local\t10.77.9.77\n", "10.77.9.77"),
    (f"atemrpi.local\t{STRIH}\natemrpi.local\t10.77.9.77\n", "10.77.9.77"),
    ("", "does not resolve"),
])
def test_atemrpi_local_must_resolve_to_exactly_this_box(box, resolved, word):
    _healthy(box)
    (box.state / "resolve").write_text(resolved)
    row = box.rows()[2]
    assert row[0] == "FAIL" and "(tally-mdns)" in row[1] and word in row[1], row


def test_an_unreachable_state_endpoint_fails_the_port_and_obs_rows(box):
    _healthy(box)
    box.close()
    box.server = None
    box.state_url = "http://127.0.0.1:%d/state" % _closed_port()
    rows = box.rows()
    assert rows[1][0] == "FAIL" and "(tally-port)" in rows[1][1] and "does not answer" in rows[1][1]
    assert rows[4][0] == "FAIL" and "(tally-lights)" in rows[4][1]
    assert rows[5][0] == "FAIL" and "(tally-obs)" in rows[5][1]


def test_obs_not_connected_fails_the_port_row(box):
    _healthy(box)
    box.close()
    box.serve_state({"pgm": 0, "pvw": 0, "program_scene": None, "preview_scene": None,
                     "studio_mode": False, "obs_connected": False, "tallies": []})
    row = box.rows()[1]
    assert row[0] == "FAIL" and "obs_connected=false" in row[1]


def test_a_program_scene_that_differs_from_obs_fails(box):
    _healthy(box)
    (box.state / "obs-program").write_text("Cam 4\n")
    row = box.rows()[5]
    assert row[0] == "FAIL" and "Cam 3" in row[1] and "Cam 4" in row[1]


def test_the_report_prints_every_row_through_ok_note_bad(box):
    _healthy(box)
    script = ('set -euo pipefail\n. "$1"\n. "$2"\nstrih_box_load strih-snv\n. "$3"\n'
              'ok() { echo "PASS $1"; }\nnote() { echo "NOTE $1"; }\nbad() { echo "FAIL $1"; }\n'
              'strih_tally_grade_report "$4" "$5"\n')
    r = subprocess.run(["bash", "-c", script, "h", str(SESSION), str(FACTS), str(LIB), str(REPO), USER],
                       capture_output=True, text=True, env=box.env(), timeout=60)
    assert r.returncode == 0, r.stderr
    assert [ln.split()[0] for ln in r.stdout.splitlines()] == ["PASS"] * 7


# --- the role gate + the wiring ----------------------------------------------------------------------

def _applies(box_name, step="16f"):
    script = ('set -euo pipefail\n. "$1"\n. "$2"\nstrih_box_load "$3"\n'
              'if WHY="$(obs_box_step_applies "$4")"; then echo RUN; else echo "SKIP $WHY"; fi\n')
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    r = subprocess.run(["bash", "-c", script, "h", str(FACTS), str(ROLE), box_name, step],
                       capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_16f_runs_on_the_strih_role_only():
    assert _applies("strih-snv") == "RUN"
    assert _applies("strih-pp") == "RUN"
    assert _applies("stream-pp") == "SKIP the stream role runs no camera tally (no camera operators on stream-pp)"


def test_setup_and_verify_call_the_lib_once_within_the_line_budget():
    s = SETUP.read_text()
    v = VERIFY.read_text()
    assert len(s.splitlines()) <= 1000 and len(v.splitlines()) <= 1000
    assert s.count('strih_tally_install "${HERE}/.." "$DESKTOP_USER"') == 1
    g = s.index('if WHY="$(obs_box_step_applies 16f)"; then')
    assert s.index('step "16e"') < s.index('step "16f"') < g < s.index('strih_tally_install "${HERE}/..') \
        < s.index("step 17 ")
    assert v.count('strih_tally_grade_report "${HERE}/.." "${STRIH_LX_USER:-newlevel}"') == 1
    i = v.index("strih_tally_grade_report")
    assert v.index("strih_program_audio_grade_report") < i
    assert v.index('if WHY="$(obs_box_step_applies 16f)"; then') < i
    # never between item 34 and 32: test_ndi_discovery_1342 runs that slice with only its own lib sourced
    assert not (v.index("# 34) NDI discovery") < i < v.index("# 32) the shared OBS-box"))
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-tally.sh"' in PROVISION.read_text()


def test_a_service_with_no_mapped_camera_fails_the_port_row(box):
    """A strih where no NDI input carries a CAM<n> source lights nothing; the grade must say so."""
    _healthy(box)
    box.close()
    box.serve_state({"pgm": 0, "pvw": 0, "program_scene": "Cam 3", "preview_scene": "Cam 5",
                     "studio_mode": True, "obs_connected": True, "camera_inputs": 0, "tallies": []})
    row = box.rows()[1]
    assert row[0] == "FAIL" and "(tally-port)" in row[1] and "no camera" in row[1], row


# --- issue 1578 v3: the tally firmware + the OTA credential + the light list ---------------------------

def test_install_writes_the_ota_credential_and_the_firmware(box):
    box.extra = {"CAMBOX_TALLY_WIFI_OTA": "ota-pw-of-the-test"}
    r = box.install()
    assert r.returncode == 0, r.stderr
    conf = box.fwroot / "etc/camera-box/tally-wifi.conf"
    assert conf.read_text() == "OTA=ota-pw-of-the-test\n" and oct(conf.stat().st_mode & 0o777) == "0o600"
    assert (box.fwroot / "usr/local/lib/camera-box/tally/flasher/espota.py").is_file()
    assert "ota-pw-of-the-test" not in r.stdout + r.stderr
    unit = (box.units / "strih-tally.service").read_text()
    assert "LoadCredential=tally-wifi:/etc/camera-box/tally-wifi.conf" in unit


def test_a_changed_ota_password_restarts_the_running_service(box):
    assert box.install().returncode == 0
    box.reset_calls()
    box.extra = {"CAMBOX_TALLY_WIFI_OTA": "new"}
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert any("try-restart strih-tally.service" in c for c in box.calls()), box.calls()
    box.reset_calls()
    assert box.install().returncode == 0               # the same value again: no restart
    assert not any("try-restart" in c for c in box.calls()), box.calls()


def test_no_firmware_asset_is_a_warning_and_the_firmware_row_fails(box):
    (served(box.release) / "tally-firmware-v9.9.9.tar.gz").unlink()
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert "WARNING: the pinned tally firmware could not be fetched" in r.stdout
    assert (box.fwroot / "etc/camera-box/tally-wifi.conf").is_file()   # the credential exists anyway
    _healthy(box)
    row = box.rows()[3]
    assert row[0] == "FAIL" and "(tally-firmware)" in row[1] and "no tally firmware" in row[1], row


def test_an_older_installed_firmware_fails_the_firmware_row(box):
    _healthy(box)
    (box.fwroot / "usr/local/lib/camera-box/tally/FIRMWARE_VERSION").write_text("1\n")
    row = box.rows()[3]
    assert row[0] == "FAIL" and "v1 installed" in row[1] and "the tally pin v9.9.9 carries v3" in row[1], row


def test_an_installed_image_that_is_not_the_pins_fails_the_firmware_row(box):
    _healthy(box)
    rows = box.rows()
    assert rows[3][0] == "OK" and "v3 of the tally release v9.9.9" in rows[3][1], rows[3]
    (box.fwroot / "usr/local/lib/camera-box/tally" / IMAGES[1]).write_bytes(b"\xe9another build")
    row = box.rows()[3]
    assert row[0] == "FAIL" and IMAGES[1] + " is not the pinned image" in row[1], row


def test_a_changed_flasher_fails_the_firmware_row(box):
    _healthy(box)
    esptool = box.fwroot / "usr/local/lib/camera-box/tally/flasher/esptool.py"
    esptool.write_text("# another esptool\n")
    row = box.rows()[3]
    assert row[0] == "FAIL" and "is not the pinned release's" in row[1], row


def test_two_lights_with_one_id_fail_the_lights_row(box):
    _healthy(box)
    box.close()
    box.serve_state({"pgm": 3, "pvw": 5, "program_scene": "Cam 3", "preview_scene": "Cam 5",
                     "studio_mode": True, "obs_connected": True, "camera_inputs": 7, "tallies": [],
                     "lights": [], "duplicate_ids": {"3": ["ESP-A-3 (10.0.0.1)", "ESP-B-3 (10.0.0.2)"]}})
    row = box.rows()[4]
    assert row[0] == "FAIL" and "id 3 on ESP-A-3 (10.0.0.1), ESP-B-3 (10.0.0.2)" in row[1], row


def test_a_service_without_the_light_list_fails_the_lights_row(box):
    _healthy(box)
    box.close()
    box.serve_state({"pgm": 3, "pvw": 5, "program_scene": "Cam 3", "preview_scene": "Cam 5",
                     "studio_mode": True, "obs_connected": True, "camera_inputs": 7, "tallies": []})
    row = box.rows()[4]
    assert row[0] == "FAIL" and "predates issue 1578" in row[1], row


# --- issue 1606: the rig-service contract v2 on :9247 (tally v0.1.1) ---------------------------------------

def _row(rows, label):
    return [r for r in rows if r[1].startswith(label)][0]


def test_a_missing_contract_api_fails_the_contract_row(box):
    """A strih-tally without rig_contract.py (or before v0.1.1) answers nothing on :9247."""
    _healthy(box)
    box.close_contract()
    box.contract_url = "http://127.0.0.1:%d/api/status" % _closed_port()
    row = _row(box.rows(), "(tally-contract)")
    assert row[0] == "FAIL" and "does not answer" in row[1] and "journalctl -u strih-tally" in row[1], row


@pytest.mark.parametrize("change, word", [
    ({"contract": 1}, "contract 1, not 2"),
    ({"state": None}, "no state on|off"),
    ({"machine": None}, "no machine"),
    ({"machine": {"name": "strih-pp", "addresses": []}}, "machine 'strih-pp', want 'strih-snv'"),
])
def test_a_status_that_misses_the_contract_fails_by_name(box, change, word):
    _healthy(box)
    box.serve_contract(_contract(**change))
    row = _row(box.rows(), "(tally-contract)")
    assert row[0] == "FAIL" and word in row[1], row


def test_a_status_without_the_boxs_address_fails(box):
    _healthy(box)
    box.serve_contract(_contract(machine={"name": "strih-snv", "addresses": ["192.0.2.9"]}))
    row = _row(box.rows(), "(tally-contract)")
    assert row[0] == "FAIL" and "lacks" in row[1] and STRIH in row[1], row


def test_a_service_switched_off_warns_and_the_rows_off_stops_are_notes(box):
    """Off (PUT /api/state) stops the OBS client and the :9240 relay by design: no light can light, so the
    contract row is a WARN (a legal state, never a FAIL; review of issue 1606: a NOTE left item 42 green),
    the :9240 rows are not graded (NOTE); the units, the mDNS name and the firmware still are."""
    _healthy(box)
    box.close()
    box.server = None
    box.state_url = "http://127.0.0.1:%d/state" % _closed_port()
    box.serve_contract(_contract(state="off"))
    rows = box.rows()
    assert len(rows) == 7
    got = {r[1].split(")")[0] + ")": r for r in rows}
    assert got["(tally-contract)"][0] == "WARN" and "state OFF" in got["(tally-contract)"][1]
    assert "no tally light can light" in got["(tally-contract)"][1], got["(tally-contract)"]
    for label in ("(tally-port)", "(tally-lights)", "(tally-obs)"):
        assert got[label][0] == "NOTE" and "not graded: strih-tally is switched off" in got[label][1], got[label]
    for label in ("(tally-units)", "(tally-mdns)", "(tally-firmware)"):
        assert got[label][0] == "OK", got[label]


def test_an_off_contract_never_hides_a_failing_unit(box):
    _healthy(box)
    box.serve_contract(_contract(state="off"))
    (box.state / "active-strih-tally.service").unlink()
    rows = box.rows()
    assert rows[0][0] == "FAIL" and "(tally-units)" in rows[0][1]


def _report(box, printers):
    script = ('set -euo pipefail\n. "$1"\n. "$2"\nstrih_box_load strih-snv\n. "$3"\n' + printers
              + 'strih_tally_grade_report "$4" "$5"\n')
    return subprocess.run(["bash", "-c", script, "h", str(SESSION), str(FACTS), str(LIB), str(REPO), USER],
                          capture_output=True, text=True, env=box.env(), timeout=60)


def test_the_report_prints_an_off_through_the_callers_warn(box):
    _healthy(box)
    box.serve_contract(_contract(state="off"))
    r = _report(box, 'ok() { echo "PASS $1"; }\nnote() { echo "NOTE $1"; }\nbad() { echo "FAIL $1"; }\n'
                     'warn() { echo "WARN $1"; }\n')
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1].startswith("WARN (tally-contract)"), r.stdout
    assert not any(ln.startswith("FAIL") for ln in r.stdout.splitlines()), r.stdout


def test_a_caller_without_warn_still_sees_the_off_and_never_fails_on_it(box):
    _healthy(box)
    box.serve_contract(_contract(state="off"))
    r = _report(box, 'ok() { echo "PASS $1"; }\nnote() { echo "NOTE $1"; }\nbad() { echo "FAIL $1"; }\n')
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1].startswith("NOTE WARN: (tally-contract)"), r.stdout
    assert not any(ln.startswith("FAIL") for ln in r.stdout.splitlines()), r.stdout


# --- review of issue 1606 -----------------------------------------------------------------------------

@pytest.mark.parametrize("code", [404, 503])
def test_a_contract_api_answering_an_http_error_names_the_code(box, code):
    _healthy(box)
    box.serve_contract(_contract(), code=code)
    row = _row(box.rows(), "(tally-contract)")
    assert row[0] == "FAIL" and "answers HTTP %d" % code in row[1], row
    assert "does not answer" not in row[1]


def test_a_template_whose_execstart_continues_on_the_next_line_is_refused(box, tmp_path):
    """systemd joins an ExecStart= ending in a backslash with the next line: the options would be appended
    to the first half only, so the installer refuses instead of rendering a broken command line."""
    box.release = fake_release_env(tmp_path, version="9.9.10", name="continued", service={
        "systemd/strih-tally.service.in": SERVICE["systemd/strih-tally.service.in"].replace(
            "--port 9240\n", "--port 9240 \\\n    --obs ws://127.0.0.1:4455\n")})
    r = box.install()
    assert r.returncode != 0
    assert "ExecStart= continues on the next line" in r.stderr, r.stderr
    assert not (box.units / "strih-tally.service").exists()


def test_an_unreadable_machine_identity_is_named_in_the_units_row(box):
    _healthy(box)
    box.extra = {"TALLY_MACHINE_MANIFEST": str(box.tmp / "no-such-generator.py")}
    row = box.rows()[0]
    assert row[0] == "FAIL" and "strih-tally.service=machine-identity-unreadable" in row[1], row
    assert "template-broken" not in row[1]


def test_machine_options_with_a_letter_outside_a_to_z_are_refused_in_any_locale(box, tmp_path):
    """[a-z] matches an accented letter under en_US.UTF-8 (measured on dev1: í); the unit line takes only
    the explicit characters tally_machine_flags_of allows."""
    svc = tmp_path / "svc"
    (svc / "systemd").mkdir(parents=True)
    (svc / "systemd" / "strih-tally.service.in").write_text(SERVICE["systemd/strih-tally.service.in"])
    box.extra = {"LC_ALL": "en_US.UTF-8"}
    r = box.run("strih_tally_unit_text", str(svc), USER, "--machine-name str\u00edh-snv --machine-address 192.0.2.1")
    assert r.returncode == 1 and "are not the machine options" in r.stderr, (r.stdout, r.stderr)
    r = box.run("strih_tally_unit_text", str(svc), USER, "--machine-name strih-snv --machine-address 192.0.2.1")
    assert r.returncode == 0, r.stderr


def _verify_block(start, end=None):
    text = VERIFY.read_text()
    i = text.index(start)
    return text[i:text.index(end, i)] if end else text[i:]


def test_verify_strih_counts_a_warn_and_names_it_in_the_summary():
    warn_def = [ln for ln in VERIFY.read_text().splitlines() if ln.startswith("warn() {")]
    assert len(warn_def) == 1, warn_def
    summary = _verify_block('echo ""\nif [ "$WARNS" -gt 0 ]', None)
    script = ('GREEN= RED= YELLOW= NC=\nFAILS=0\nWARNS=0\n%s\nwarn "(tally-contract) off"\n%s'
              % (warn_def[0], summary))
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    assert lines[0] == "WARN (tally-contract) off"
    assert "1 WARN" in r.stdout and "ALL CLEAR" in r.stdout, r.stdout
    r = subprocess.run(["bash", "-c", script.replace('warn "(tally-contract) off"\n', "")],
                       capture_output=True, text=True, timeout=30)
    assert "WARN" not in r.stdout and "ALL CLEAR" in r.stdout, r.stdout


def test_where_vswitcher_cuts_the_lamps_are_compared_with_its_program_1676(tmp_path):
    lib = '. "%s"\nCUTTER=vswitcher\nstrih_tally_program_row "Cam 2"\n' % LIB
    for program, want in (("cam2", "OK|(tally-obs)"), ("cam5", "FAIL|(tally-obs)"), ("media", "NOTE|(tally-obs)"), ("", "FAIL|(tally-obs)")):
        doc = tmp_path / "state.json"
        doc.write_text('{"program":"%s","preview":"cam5"}' % program if program else "")
        r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + lib], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "STRIH_VSWITCHER_STATE_URL": doc.as_uri()})
        assert r.returncode == 0 and r.stdout.startswith(want), (program, r.stdout, r.stderr)
