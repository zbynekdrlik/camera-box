"""Issue 1561 / dcontroller#260: the OBS of a Linux OBS box is switched on and off at its ONE contract address,
:8899. obs-rig (the pinned obs release, loopback :8897) does the switching; this pins what camera-box adds:

  * the status carries obs-rig's word (`switchable`, `state`) next to the picture's own health;
  * `PUT /api/state` reaches obs-rig unchanged, with the caller named, and its refusals come back unchanged;
  * the OBS unit's start condition holds OBS back ONLY on obs-rig's "off" -- a missing or broken obs-rig never;
  * setup installs the unit + drop-in, verify-strih grades them and names a switched-off OBS.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "strih-obs-rig.sh"
for p in (str(SCRIPTS), str(Path(__file__).resolve().parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import bundle_state_switch as sw  # noqa: E402
from test_bundle_state_status_1600 import Box, CAMS, render  # noqa: E402

_spec = importlib.util.spec_from_file_location("bss_1561", SCRIPTS / "bundle-state-server.py")
bss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bss)


class FakeRig:
    """obs-rig's two routes, answering what the test set."""

    def __init__(self):
        self.state, self.active, self.refuse, self.puts, self.on_put = "on", "active", None, [], None
        rig = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, code, doc):
                body = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _doc(self):
                return {"app": "obs", "contract": 2, "state": rig.state, "switchable": True, "health": "ok",
                        "obs": {"unit": "strih-obs.service", "active": rig.active}}

            def do_GET(self):
                self._answer(200, self._doc())

            def do_PUT(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                rig.puts.append((self.path, body, self.headers.get("User-Agent")))
                if rig.refuse:
                    self._answer(*rig.refuse)
                    return
                rig.state = json.loads(body)["state"]
                if rig.on_put:
                    rig.on_put()
                self._answer(202, self._doc())

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addr = f"127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def rig():
    r = FakeRig()
    yield r
    r.close()


def _box(tmp_path, addr):
    b = Box(tmp_path)
    b.c.status.switch = sw.Switch(addr)
    return b


# --- the status ------------------------------------------------------------------------------------------------

def test_the_status_is_switchable_once_obs_rig_answers(tmp_path, rig):
    doc = _box(tmp_path, rig.addr).run(0, 120, render(), *CAMS)
    assert (doc["state"], doc["health"], doc["switchable"]) == ("on", "ok", True)


def test_without_an_obs_rig_declared_nothing_changes(tmp_path):
    doc = Box(tmp_path).run(0, 120, render(), *CAMS)
    assert (doc["health"], doc["problems"], doc["switchable"]) == ("ok", [], False)


def test_a_silent_obs_rig_is_said_and_the_picture_is_still_judged(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    rig.close()
    doc = b.run(0, 120, render(), *CAMS)
    assert (doc["state"], doc["health"], doc["switchable"]) == ("on", "warn", False)
    assert doc["problems"] == ["Vypínač OBS neodpovedá, OBS sa teraz nedá na diaľku vypnúť ani zapnúť"]


def test_switched_off_and_closed_is_off_and_ok(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    b.write(121, "==== Shutting down ==================================================")
    rig.state = "off"
    doc = b.sample(126)
    assert (doc["state"], doc["health"], doc["problems"]) == ("off", "ok", [])


def test_switched_off_after_a_crash_is_not_an_alarm(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    rig.state = "off"
    doc = b.sample(400)  # the log went silent without the shutdown line
    assert (doc["state"], doc["health"]) == ("off", "ok")


def test_the_last_lines_of_an_obs_that_was_killed_are_no_alarm(tmp_path, rig):
    """30.12.2026, stream-snv: OBS needed 15 s to go and wrote until then; the page said for 40 s that it still ran."""
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    rig.state = "off"
    for start in (120, 130):
        assert b.run(start, start + 10, render(), *CAMS)["health"] == "ok"
    for at in (140, 150, 160, 170):
        doc = b.sample(at)
        assert (doc["state"], doc["health"], doc["problems"]) == ("off", "ok", []), at


def test_switched_off_but_still_running_is_bad(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    rig.state = "off"
    doc = b.run(120, 150, render(), *CAMS)
    assert (doc["state"], doc["health"]) == ("off", "bad")
    assert doc["problems"] == ["OBS beží, hoci je vypnuté"]


def test_a_change_is_read_back_at_once_and_old_facts_are_not_judged_against_it(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    code, _ = b.c.status.switch.put(b'{"state": "off"}', "test", b.c.clock)
    doc = b.status()
    assert code == 202 and (doc["state"], doc["health"]) == ("off", "ok")
    b.write(121, "==== Shutting down ==================================================")
    b.sample(126)
    b.now = 130
    b.c.status.switch.put(b'{"state": "on"}', "test", b.c.clock)
    doc = b.status()
    assert (doc["state"], doc["health"], doc["problems"]) == ("on", "warn", ["OBS práve štartuje, stav sa ešte zisťuje"])


@pytest.mark.parametrize("active,health", [("inactive", "warn"), ("failed", "bad")])
def test_switched_on_but_not_running_is_never_a_calm_off(tmp_path, rig, active, health):
    """review of 15.12.: a launcher that fails after a switch-on read off / ok a minute later"""
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    b.write(121, "==== Shutting down ==================================================")
    b.sample(126)
    b.now = 130
    b.c.status.switch.put(b'{"state": "on"}', "test", b.c.clock)
    rig.active = active
    doc = b.sample(200)
    assert (doc["state"], doc["health"], doc["problems"]) == ("on", health, ["OBS je zapnuté, ale nebeží"])


def test_a_pass_during_the_stop_is_older_than_the_change(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)

    def stopping():  # 8 s into the stop a pass still sees a live log; the stop ends 2 s later
        b.write(128, render())
        b.sample(128)
        b.now = 130
    rig.on_put = stopping
    assert b.c.status.switch.put(b'{"state": "off"}', "test", b.c.clock)[0] == 202
    doc = b.status()
    assert (doc["state"], doc["health"], doc["problems"]) == ("off", "ok", [])


# --- PUT /api/state --------------------------------------------------------------------------------------------

@pytest.fixture
def server(tmp_path, rig):
    b = _box(tmp_path, rig.addr)
    b.run(0, 120, render(), *CAMS)
    state = bss._State()
    state.output = b.c
    srv = ThreadingHTTPServer(("127.0.0.1", 0), bss.make_handler(SimpleNamespace(obs_log_dir=str(tmp_path)), state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{srv.server_address[1]}", box=b, rig=rig, dir=tmp_path)
    srv.shutdown()
    srv.server_close()


def _put(url, body, path="/api/state", **headers):
    req = urllib.request.Request(url + path, data=body, method="PUT", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else None


def test_the_bundle_facts_say_what_obs_is_switched_to(server, monkeypatch):
    """issue 1656: the dev1 watchdogs read these facts, and an OBS that is off on purpose is no fault."""
    facts = {"obs_version": "32.2.0"}
    monkeypatch.setattr(bss, "gather_from_args", lambda args: facts)

    def read():
        with urllib.request.urlopen(server.url + "/bundle-state.json", timeout=10) as r:
            return json.loads(r.read())
    assert read() == {"obs_version": "32.2.0", "obs_switch": "on"}
    _put(server.url, b'{"state":"off"}')
    assert read()["obs_switch"] == "off" and facts == {"obs_version": "32.2.0"}
    server.box.c.status.switch.state = None   # obs-rig does not answer: no word, never a guessed one
    assert "obs_switch" not in read()


def test_a_put_switches_and_answers_the_status(server):
    code, doc = _put(server.url, b'{"state":"off"}', **{"User-Agent": "dcontroller/9", "X-Dcontroller-User": "zbynek"})
    assert code == 202 and (doc["app"], doc["state"], doc["switchable"]) == ("obs", "off", True)
    path, body, agent = server.rig.puts[0]
    assert (path, body) == ("/api/state", b'{"state":"off"}')
    assert "127.0.0.1" in agent and "dcontroller/9" in agent and "zbynek" in agent, "obs-rig logs who asked"


@pytest.mark.parametrize("code,text", [(400, "body has no \"state\""), (409, "another state change runs"), (500, "x")])
def test_a_refusal_comes_back_unchanged(server, code, text):
    server.rig.refuse = (code, {"error": text})
    assert _put(server.url, b'{}') == (code, {"error": text})
    assert server.box.status()["state"] == "on"


@pytest.fixture
def program(tmp_path, monkeypatch):
    """the box's `stream-program`; .ran = what it was asked and what obs-rig had got by then"""
    def write(text):
        exe = tmp_path / "stream-program"
        exe.write_text('#!/bin/sh\necho "$@" >> %s\n%s\n' % (ran, text))
        exe.chmod(0o755)
        monkeypatch.setattr(sw, "STREAM_PROGRAM", str(exe))
        return ran
    ran = tmp_path / "ran"
    return write


def _settled(server):
    for _ in range(100):
        if not server.box.c.status.switch.returning:
            return server.box.c.status_document()
        time.sleep(0.05)
    raise AssertionError("the way back never ended")


def test_on_is_the_way_back_from_streamer(server, program):
    """issue 1759: streamer holds OBS back, so the button ends it first; dcontroller waits 10 s for an answer"""
    ran = program("while [ ! -e %s/go ]; do sleep 0.05; done" % server.dir)
    assert _put(server.url, b'{"state":"off"}')[0] == 202 and not ran.exists()
    code, doc = _put(server.url, b'{"state":"on"}')
    assert (code, doc["state"], doc["health"]) == (202, "on", "warn") and "zo streamera" in doc["problems"][0]
    assert _put(server.url, b'{"state":"on"}')[0] == 202   # a second press starts no second change
    assert _put(server.url, b'{"state":"off"}')[0] == 409
    (server.dir / "go").touch()
    assert _settled(server)["state"] == "on" and ran.read_text() == "obs\n"
    assert [json.loads(p[1])["state"] for p in server.rig.puts] == ["off"]   # stream-program switches obs-rig itself


@pytest.mark.parametrize("rc,text", [(1, "nepodaril"), (4, "bez vysielania")])
def test_a_way_back_that_failed_is_bad_until_the_next_press(server, program, rc, text):
    program("echo 'stream-program: no' >&2; exit %d" % rc)
    assert _put(server.url, b'{"state":"on"}')[0] == 202
    doc = _settled(server)
    assert doc["health"] == "bad" and text in doc["problems"][0]
    program("exit 0")
    _put(server.url, b'{"state":"on"}')
    assert not any(text in p for p in _settled(server)["problems"])


def test_a_body_that_is_no_state_goes_to_obs_rig_as_it_is(server, program):
    ran = program("exit 0")
    server.rig.refuse = (400, {"error": "no"})
    assert _put(server.url, b'["on"]') == (400, {"error": "no"}) and not ran.exists()


def test_a_put_without_an_answering_obs_rig_is_refused(server):
    server.rig.close()
    code, doc = _put(server.url, b'{"state":"off"}')
    assert code == 503 and "obs-rig" in doc["error"]


def test_a_box_without_obs_rig_refuses_the_switch(tmp_path, server):
    server.box.c.status.switch = None
    code, doc = _put(server.url, b'{"state":"off"}')
    assert code == 400 and "switch" in doc["error"] and server.rig.puts == []


def test_only_the_state_route_takes_a_put_and_only_a_small_body(server):
    assert _put(server.url, b"{}", path="/bundle-state.json")[0] == 404
    assert _put(server.url, b"x" * 5000)[0] == 400
    assert server.rig.puts == []


# --- the units -------------------------------------------------------------------------------------------------

def _bash(script, *args):
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\n' + script, "h", *map(str, args)],
                          capture_output=True, text=True, timeout=60)


def _condition(tmp_path, fake):
    """The drop-in's ExecCondition run the way systemd runs it, with obs-rig replaced by FAKE (None = missing)."""
    prog = tmp_path / "obs-rig"
    if fake is not None:
        prog.write_text(fake)
        prog.chmod(0o755)
    line = next(ln for ln in _bash("strih_obs_rig_dropin_text").stdout.splitlines() if ln.startswith("ExecCondition="))
    cmd = line.removeprefix("ExecCondition=/bin/sh -c '").removesuffix("'")
    assert cmd != line and "'" not in cmd
    cmd = cmd.replace("/opt/obs-genlock/bin/obs-rig", str(prog)).replace("%S", str(tmp_path)).replace("$$", "$")
    return subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, timeout=20).returncode


@pytest.mark.parametrize("fake,starts", [
    (None, True), ("#!/bin/sh\nexit 0\n", True), ("#!/bin/sh\nexit 1\n", False),
    ("#!/bin/sh\nexit 2\n", True), ("#!/no/such/interpreter\n", True), ("#!/bin/sh\nkill -9 $$\n", True)])
def test_only_obs_rigs_off_holds_obs_back(tmp_path, fake, starts):
    assert (_condition(tmp_path, fake) == 0) is starts


def test_the_unit_serves_the_loopback_and_shares_the_state_file():
    unit = (REPO / "systemd/obs-rig.service").read_text()
    server = (REPO / "systemd/strih-bundle-state-server.service").read_text()
    drop = _bash("strih_obs_rig_dropin_text").stdout
    addr, state = "127.0.0.1:8897", "--state-file %S/obs-rig/state.json"
    assert f"--listen {addr}" in unit and f"--obs-rig {addr}" in server
    assert state in unit and state in drop
    assert "--unit strih-obs.service" in unit and "WantedBy=default.target" in unit


def test_setup_installs_it_before_the_status_server_and_verify_grades_it():
    setup, verify = (SCRIPTS / "setup-strih.sh").read_text(), (SCRIPTS / "verify-strih.sh").read_text()
    call = setup.index("strih_obs_rig_install \"$USER_HOME\" \"$DESKTOP_USER\"")
    assert setup.index("strih_install_bundle_prefix \"$GENLOCK_DIR\"") < call < setup.index('step 9 ":8899')
    assert "strih_obs_rig_verify_row \"$USER_HOME\"" in verify


def test_the_next_bundle_installs_over_the_running_obs_rig(tmp_path):
    """obs-rig runs from /opt/obs-genlock all the time: the kernel refuses to write into a running program"""
    line = next(ln.strip() for ln in (SCRIPTS / "setup-strih.sh").read_text().splitlines()
                if ln.strip().startswith("cp -a") and "STRIH_LX_BUNDLE_SRC" in ln and "GENLOCK_DIR" in ln)
    src, dst = tmp_path / "src/bin", tmp_path / "dst/bin"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    for d in (src, dst):
        shutil.copy2("/bin/sleep", d / "obs-rig")
    proc = subprocess.Popen([str(dst / "obs-rig"), "30"])
    try:
        r = subprocess.run(["bash", "-c", 'fail(){ echo "FAIL $*" >&2; exit 1; }\n' + line],
                           env={"PATH": "/usr/bin:/bin", "STRIH_LX_BUNDLE_SRC": str(src.parent),
                                "GENLOCK_DIR": str(dst.parent)}, capture_output=True, text=True, timeout=20)
    finally:
        proc.kill()
        proc.wait()
    assert r.returncode == 0, r.stderr


GRADE = 'ok(){ echo "OK $*"; }; bad(){ echo "BAD $*"; }; strih_obs_rig_grade "$1" "$2"'


@pytest.mark.parametrize("doc,want", [
    ({"state": "on", "version": "0.4.85", "switchable": True}, "OK"),
    ({"state": "off", "version": "0.4.85", "switchable": True}, "BAD"),
    ({"state": "on", "version": "0.4.82", "switchable": True}, "BAD"),
    ({}, "BAD")])
def test_verify_grades_the_answer(doc, want):
    r = _bash(GRADE, json.dumps(doc), "v0.4.85")
    assert r.returncode == 0 and r.stdout.startswith(want), (r.stdout, r.stderr)
    if doc.get("state") == "off":
        assert "switched OFF" in r.stdout


def test_verify_without_an_answer_is_bad():
    assert _bash(GRADE, "", "v0.4.85").stdout.startswith("BAD")


def test_install_writes_the_unit_and_the_dropin(tmp_path):
    me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    r = _bash('sudo(){ echo "SUDO $*"; }; strih_user_home_dir(){ mkdir -p "$3"; }; warn(){ echo "WARN $*"; }\n'
              'strih_obs_rig_install "$1" "$2"', tmp_path, me)
    assert r.returncode == 0, r.stderr
    units = tmp_path / ".config/systemd/user"
    assert (units / "obs-rig.service").read_text() == (REPO / "systemd/obs-rig.service").read_text()
    assert "ExecCondition=" in (units / "strih-obs.service.d/20-obs-rig.conf").read_text()
    assert "enable obs-rig.service" in r.stdout and "restart obs-rig.service" in r.stdout
