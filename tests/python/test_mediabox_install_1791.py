"""Issue 1791 -- a computer installs the pinned version of its programs itself, and goes back when one is not well.

The whole run of scripts/mediabox_install.py is real: the bundles are real archives fetched by curl from a folder, and the
program and dcontroller answer over HTTP. Only scripts/mediabox-install-rows.sh of a test bundle is a stand-in, which
does to the "computer" what the real installers do: the link of the program, and what it then says of itself.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import mediabox_install as mi  # noqa: E402
from test_cambox_self_install_1791 import UNREAD  # noqa: E402

FREE = {"stream": {"live": "no"}, "recording": {"active": False}}
OK_ROWS = ["OK|(vswitcher-release) v1.2.0, every file as released", "NOTE|(vswitcher-state) vswitcher is chosen"]
STATUS = {"version": "1.2.0", "state": "on", "health": "ok", "problems": []}


# --- the decisions ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("program,state,free", [
    ("vswitcher", FREE, True),
    ("vswitcher", {**FREE, "stream": {"live": "yes"}}, False),
    ("vswitcher", {**FREE, "stream": {"live": "unknown"}}, False),
    ("vswitcher", {**FREE, "recording": {"active": True}}, False),
    ("vswitcher", {}, False),
    ("vswitcher", None, False),
    ("streamer", {"broadcast": {"on": False}, "recording": {"on": False}}, True),
    ("streamer", {"broadcast": {"on": True}, "recording": {"on": False}}, False),
    ("streamer", {"broadcast": {"on": False}, "recording": {"on": True}}, False),
    ("streamer", {"broadcast": {"on": None}, "recording": {"on": False}}, False),
    ("streamer", FREE, False),
])
def test_only_a_program_that_plainly_says_so_is_free(program, state, free):
    assert (mi.not_free(program, state) is None) is free


@pytest.mark.parametrize("change,rows,cameras,said", [
    ({}, OK_ROWS, ["cam2"], None),
    ({"version": "1.1.0"}, OK_ROWS, ["cam2"], "it runs 1.1.0, not 1.2.0"),
    ({"state": "off"}, OK_ROWS, ["cam2"], "it is off"),
    ({"health": "warning", "problems": ["no clock"]}, OK_ROWS, ["cam2"], "it says warning: no clock"),
    ({}, OK_ROWS, [], "no picture from cam2"),
    ({}, [], ["cam2"], "its files were not graded"),
    ({}, [*OK_ROWS, "FAIL|(vswitcher-config) not as the facts say"], ["cam2"], "(vswitcher-config) not as the facts say"),
    ({}, [*OK_ROWS, "FAIL|(intercom-picture) another program's row"], ["cam2"], None),
])
def test_well_is_version_state_health_files_and_the_cameras_it_had(change, rows, cameras, said):
    assert mi.not_well("vswitcher", "1.2.0", {**STATUS, **change}, rows, ["cam2"], cameras) == said


def test_no_status_is_not_well_but_a_program_that_is_off_is_judged_by_its_files():
    assert mi.not_well("vswitcher", "1.2.0", None, OK_ROWS) == "no status"
    assert mi.not_well("vswitcher", "1.2.0", None, OK_ROWS, chosen=False) is None


@pytest.mark.parametrize("want,runs,good,refused,what", [
    ("1.2.0", "1.1.0", "old", [], "switch"),
    ("1.1.0", "1.2.0", "old", [], "switch"),       # a pin that goes back is followed too
    ("1.2.0", "1.1.0", None, [], "none"),
    ("1.2.0", "1.1.0", "old", ["1.2.0"], "none"),
    ("1.3.0", "1.1.0", "old", ["1.2.0"], "switch"),
    ("1.2.0", "1.2.0", "old", [], "mark"),
    ("1.2.0", "1.2.0", "new", [], "none"),
    (None, "1.2.0", "old", [], "none"),
])
def test_what_one_run_does(want, runs, good, refused, what):
    assert mi.step("vswitcher", want, runs, "new", good, refused)[0] == what


# --- a whole run ------------------------------------------------------------------------------------------------

ROWS = """#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
v="$(sed -n 's/^VSWITCHER_RELEASE_TAG=//p' "$here/scripts/vswitcher-release.pin")"
case "$1" in self*) exec bash "$here/scripts/real-rows.sh" "$@" ;; esac
[ "$3" = strih-test ]
if [ "$1" = install ]; then
  echo "$v" >> "$FAKE/installs"
  [ -f "$VSWITCHER_RELEASE_CACHE/$v/vswitcher-$v-linux-amd64.tar.zst" ]
  ln -sfn "vswitcher-$v" "$5/.local/lib/vswitcher"
  [ ! -f "$FAKE/dies-$v" ] || { kill -9 "$PPID"; exit 1; }
  [ ! -f "$FAKE/fails-$v" ] || exit 1
else
  echo "OK|(vswitcher-release) $v, every file as released"
fi
"""


class Computer:
    def __init__(self, tmp_path, monkeypatch):
        self.dir, self.offer, self.home = tmp_path, tmp_path / "offer", tmp_path / "home"
        self.calls, self.state, self.may = [], json.loads(json.dumps(FREE)), {"may": True, "why": ""}
        self.sick, self.unit, self.listed = set(), "", "strih-test | https://example.com/candidate\n"
        for d in (self.offer, self.home / ".local/lib", self.home / ".config/systemd/user/default.target.wants"):
            d.mkdir(parents=True)
        (self.home / ".config/systemd/user/default.target.wants/vswitcher.target").symlink_to("../vswitcher.target")
        self.link = self.home / ".local/lib/vswitcher"
        self.server = HTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        (tmp_path / "machine.json").write_text('{"name": "strih-test"}')
        (tmp_path / "install.json").write_text(json.dumps({"bundle": self.offer.as_uri(), "may_change": self.url + "/may"}))
        monkeypatch.setenv("FAKE", str(tmp_path))
        for name, value in {
            "STATE": tmp_path / "state", "RUN": tmp_path / "run", "CONFIG": tmp_path / "install.json",
            "MACHINE": tmp_path / "machine.json", "HOME": str(self.home), "WELL_WITHIN_S": 0.3, "WELL_FOR_S": 0.05,
            "LOOK_S": 0.05, "PROGRAMS": {"vswitcher": {"url": self.url, "target": "vswitcher.target"}},
        }.items():
            monkeypatch.setattr(mi, name, value)

    def _handler(self):
        computer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, data, code=200):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                runs = os.readlink(computer.link).removeprefix("vswitcher-v")
                if self.path == "/api/status":
                    self.answer({**STATUS, "version": runs, "health": "error" if runs in computer.sick else "ok"})
                elif self.path == "/api/v1/state":
                    self.answer(computer.state)
                elif self.path == "/api/v1/cameras":
                    self.answer([{"camera": "cam2", "signal": "ok"}])
                elif self.path == "/may/strih-test?who=zbynekdrlik/mediabox":   # issue 1791: our own booking is no "no" then
                    self.answer(computer.may)
                else:
                    self.answer({}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                computer.calls.append((self.path, body))
                self.answer({"lease": "L1"} if self.path.endswith("/take") else {"given": True})
        return Handler

    def release(self, version, program=None):
        """Offer a bundle that pins VERSION; its archive is already in the cache, the test needs no network. PROGRAM = the
        text of the mediabox_install.py in it, with the real libs that put it on a computer."""
        name = f"vswitcher-v{version}-linux-amd64.tar.zst"
        archive = mi.STATE / "archives/vswitcher" / f"v{version}" / name
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_text(version)
        commit = hashlib.sha1((version + (program or "")).encode()).hexdigest()
        pin = (f"VSWITCHER_RELEASE_TAG=v{version}\n"
               f"VSWITCHER_LINUX_AMD64_SHA256={hashlib.sha256(version.encode()).hexdigest()}\n")
        files = {"BUNDLE.json": json.dumps({"commit": commit}), "scripts/vswitcher-release.pin": pin,
                 "scripts/mediabox-install-rows.sh": ROWS}
        if program is not None:
            files |= {"scripts/mediabox_install.py": program, "scripts/strih-boxes/strih-test.env": "",
                      "scripts/mediabox-install-boxes.txt": self.listed, "scripts/real-rows.sh": (SCRIPTS / "mediabox-install-rows.sh").read_text()}
            files |= {f"scripts/lib/{p.name}": p.read_text() for p in (SCRIPTS / "lib").glob("*.sh")}
            files |= {f"systemd/{p.name}": p.read_text() + self.unit for p in (REPO / "systemd").glob("mediabox-install.*")}
        with tarfile.open(self.offer / mi.BUNDLE, "w:gz") as tar:
            for path, text in files.items():
                info = tarfile.TarInfo(path)
                info.size = len(text.encode())
                tar.addfile(info, io.BytesIO(text.encode()))
        sha = hashlib.sha256((self.offer / mi.BUNDLE).read_bytes()).hexdigest()
        (self.offer / f"{mi.BUNDLE}.sha256").write_text(f"{sha}  {mi.BUNDLE}\n")
        return commit

    def run(self, *args):
        rc = mi.main(list(args))
        return rc, json.loads((mi.RUN / "last.json").read_text())["programs"].get("vswitcher")

    def installs(self):
        f = self.dir / "installs"
        return f.read_text().split() if f.exists() else []


@pytest.fixture
def computer(tmp_path, monkeypatch):
    c = Computer(tmp_path, monkeypatch)
    c.link.symlink_to("vswitcher-v1.1.0")
    c.release("1.1.0")
    assert c.run()[1]["result"] == "good"
    assert c.installs() == [] and c.calls == []
    yield c
    c.server.shutdown()


def test_a_new_version_is_installed_under_a_hold_that_is_given_back(computer):
    computer.release("1.2.0")
    rc, said = computer.run()
    assert (rc, said["result"], said["runs"]) == (0, "done", "1.2.0")
    assert [path for path, _ in computer.calls] == ["/may/strih-test/take", "/may/give"]
    assert computer.calls[0][1]["who"] == "zbynekdrlik/mediabox" and computer.calls[1][1] == {"lease": "L1"}
    assert computer.run()[1]["why"] == "right"
    assert computer.installs() == ["v1.2.0"]


@pytest.mark.parametrize("fault", ["sick", "fails"])
def test_a_version_that_is_not_well_goes_back_by_itself_and_is_not_tried_again(computer, fault):
    computer.release("1.2.0")
    if fault == "sick":
        computer.sick.add("1.2.0")
    else:
        (computer.dir / "fails-v1.2.0").touch()
    rc, said = computer.run()
    assert (rc, said["result"], said["runs"]) == (1, "back", "1.1.0")
    assert computer.calls[-1][0] == "/may/give"
    rc, said = computer.run()
    assert (rc, said["result"]) == (0, "none") and "not tried again" in said["why"]
    assert computer.installs() == ["v1.2.0", "v1.1.0"]
    computer.release("1.3.0")
    assert computer.run()[1]["result"] == "done"


def test_when_the_way_back_is_not_well_either_it_says_so(computer):
    computer.release("1.2.0")
    computer.sick |= {"1.1.0", "1.2.0"}
    rc, said = computer.run()
    assert (rc, said["result"]) == (1, "broken")


@pytest.mark.parametrize("no", ["dcontroller", "broadcast", "recording", "no answer"])
def test_every_answer_but_a_plain_yes_changes_nothing(computer, no):
    computer.release("1.2.0")
    if no == "dcontroller":
        computer.may = {"may": False, "why": "an event from 08:00"}
    elif no == "broadcast":
        computer.state["stream"]["live"] = "yes"
    elif no == "recording":
        computer.state["recording"]["active"] = True
    else:
        computer.may = "yes"
    rc, said = computer.run()
    assert rc == 0 and (said is None or (said["result"], said["runs"]) == ("waits", "1.1.0"))
    assert os.readlink(computer.link) == "vswitcher-v1.1.0"
    assert computer.installs() == [] and computer.calls == []


def test_while_dcontroller_says_no_nothing_is_downloaded(computer, monkeypatch):
    """An event on the computer: the sha256 of the offer (86 bytes) may be read, no bundle and no archive."""
    computer.release("1.2.0")
    shutil.rmtree(mi.STATE / "archives/vswitcher/v1.2.0")
    computer.may = {"may": False, "why": "an event from 08:00"}
    got = []
    real = mi.download
    monkeypatch.setattr(mi, "download", lambda url, to: (got.append(url.rsplit("/", 1)[1]), real(url, to)))
    assert mi.main([]) == 0
    assert got == [f"{mi.BUNDLE}.sha256"]
    told = json.loads((mi.RUN / "last.json").read_text())
    assert told["waits"] == "dcontroller: an event from 08:00"


def test_without_a_version_known_to_be_well_nothing_is_switched(tmp_path, monkeypatch):
    c = Computer(tmp_path, monkeypatch)
    c.link.symlink_to("vswitcher-v1.1.0")
    c.release("1.2.0")
    assert "no way back" in c.run()[1]["why"]
    c.release("1.1.0")
    c.sick.add("1.1.0")
    assert "no way back" in c.run()[1]["why"]
    assert c.installs() == []


def test_a_run_that_dies_in_the_middle_is_undone_by_the_next_one(computer):
    computer.release("1.2.0")
    (computer.dir / "dies-v1.2.0").touch()
    names = ("STATE", "RUN", "CONFIG", "MACHINE", "HOME", "WELL_WITHIN_S", "WELL_FOR_S", "LOOK_S", "PROGRAMS")
    code = "import sys; from pathlib import Path, PosixPath; import mediabox_install as m\n"
    code += "".join(f"m.{n} = {getattr(mi, n)!r}\n" for n in names) + "sys.exit(m.main([]))"
    died = subprocess.run([sys.executable, "-c", code], cwd=REPO / "scripts", check=False, capture_output=True)
    assert died.returncode == -9
    assert os.readlink(computer.link) == "vswitcher-v1.2.0"
    rc, said = computer.run()
    assert (rc, said["result"], said["runs"]) == (1, "back", "1.1.0") and "cut off" in said["why"]
    assert "not tried again" in computer.run()[1]["why"]


def test_looking_changes_nothing(computer):
    before = (mi.STATE / "state.json").read_text()
    computer.release("1.2.0")
    assert computer.run("--look")[1] == {"runs": "1.1.0", "wanted": "1.2.0", "result": "waits", "why": "1.1.0 -> 1.2.0"}
    assert (mi.STATE / "state.json").read_text() == before and computer.calls == []


def test_a_bundle_that_is_not_the_one_named_is_refused(computer):
    computer.release("1.2.0")
    (computer.offer / f"{mi.BUNDLE}.sha256").write_text("0" * 64 + "\n")
    assert mi.main([]) == 1
    assert "not the one" in json.loads((mi.RUN / "last.json").read_text())["error"]
    assert computer.installs() == []


def test_only_what_is_needed_stays_on_the_disk(computer):
    for version in ("1.2.0", "1.3.0"):
        computer.release(version)
        computer.run()
    assert {p.name for p in (mi.STATE / "archives/vswitcher").iterdir()} == {"v1.3.0"}
    assert len(list((mi.STATE / "bundles").iterdir())) == 1


def test_a_computer_without_the_settings_does_nothing(computer):
    mi.CONFIG.unlink()
    computer.release("1.2.0")
    assert mi.main([]) == 0
    assert computer.installs() == []


# --- the program itself -----------------------------------------------------------------------------------------

NAMES = ("STATE", "RUN", "FORMER", "CONFIG", "MACHINE", "HOME", "WELL_WITHIN_S", "WELL_FOR_S", "LOOK_S", "PROGRAMS")


class Updater:
    """The installed program of a computer: what it is, and what systemd heard."""

    def __init__(self, computer, monkeypatch):
        self.computer, self.fs, self.log = computer, computer.dir / "fs", computer.dir / "systemctl"
        self.file = self.fs / "usr/local/sbin/mediabox-install"
        self.former = Path(f"{self.file}.former")
        monkeypatch.setattr(mi, "FORMER", self.former)
        monkeypatch.setenv("UNITS", str(self.fs / "etc/systemd/system"))
        self.stub("systemctl", UNREAD + f'echo "$*" >> "{self.log}"')
        self.stub("findmnt", "echo rw,relatime")
        monkeypatch.setenv("PATH", f"{computer.dir / 'stub'}:{os.environ['PATH']}")
        monkeypatch.setenv("MEDIABOX_INSTALL_ROOT", str(self.fs))
        self.install("first")
        assert self.run()[1] == {"result": "done", "why": "the next run is the new one"} and self.has("first")

    def stub(self, name, text):
        (self.computer.dir / "stub").mkdir(exist_ok=True)
        (self.computer.dir / "stub" / name).write_text(f"#!/usr/bin/env bash\n{text}\n")
        (self.computer.dir / "stub" / name).chmod(0o755)

    @staticmethod
    def text(mark, fault=""):
        here = "".join(f"{n} = {getattr(mi, n)!r}\n" for n in NAMES)
        return (SCRIPTS / "mediabox_install.py").read_text().replace(
            'if __name__ == "__main__":', f'from pathlib import PosixPath  # {mark}\n{here}{fault}\nif __name__ == "__main__":')

    def install(self, mark, version="1.1.0", fault=""):
        self.computer.release(version, self.text(mark, fault))

    def start(self):
        """One run as systemd starts it: the program that lies there."""
        rc = subprocess.run([sys.executable, str(self.file)], check=False, capture_output=True).returncode
        return rc, json.loads((mi.RUN / "last.json").read_text())

    def has(self, mark):
        return f"# {mark}\n" in self.file.read_text()

    def run(self):
        self.log.write_text("")
        rc = mi.main([])
        return rc, json.loads((mi.RUN / "last.json").read_text()).get("updater")


@pytest.fixture
def updater(computer, monkeypatch):
    return Updater(computer, monkeypatch)


def test_a_release_brings_the_program_its_units_and_its_settings(updater):
    assert json.loads((updater.fs / "etc/mediabox/install.json").read_text())["bundle"] == "https://example.com/candidate"
    assert updater.run() == (0, None) and updater.log.read_text() == ""
    updater.install("second")
    assert updater.run()[1]["result"] == "done"
    assert updater.file.read_text() == updater.text("second") and updater.log.read_text() == ""     # no unit changed
    updater.computer.unit = "# changed\n"
    updater.install("third")
    assert updater.run()[1]["result"] == "done" and updater.log.read_text() == "daemon-reload\n"


def test_it_comes_after_the_programs_and_while_dcontroller_says_yes(updater):
    updater.install("second", version="1.2.0")
    assert updater.run() == (0, None) and updater.computer.installs() == ["v1.2.0"]
    open_change = {"programs": {"vswitcher": {"trying": "x"}}}
    bundle = next(b for b in (mi.STATE / "bundles").iterdir() if "# second" in (b / "scripts/mediabox_install.py").read_text())
    assert mi.renew(bundle, open_change, "", "strih-test") is None
    updater.computer.may = {"may": False, "why": "an event"}
    assert updater.run()[0] == 0 and updater.file.read_text() == updater.text("first")
    updater.computer.may = {"may": True}
    assert updater.run()[1]["result"] == "done" and updater.file.read_text() == updater.text("second")


@pytest.mark.parametrize("broken", ["def (", "import nothing_like_it", "", "raise SystemExit(0)"])
def test_a_program_that_does_not_even_look_is_not_taken(updater, broken):
    updater.computer.release("1.1.0", broken)
    rc, said = updater.run()
    assert (rc, said["result"]) == (1, "none") and "the former one stays" in said["why"]
    assert updater.file.read_text() == updater.text("first")
    updater.install("second")
    assert updater.run()[1]["result"] == "done"


@pytest.mark.parametrize("at", [1, 2, 3, 4, 5])
def test_a_cut_leaves_the_one_or_the_other_and_the_next_run_goes_on(updater, at):
    updater.computer.unit = "# changed\n"
    updater.install("second")
    count = updater.computer.dir / "count"
    updater.stub("sync", f'echo >> "{count}"; [ "$(wc -l < "{count}")" != {at} ] || kill -9 "$PPID"')
    assert updater.run()[0] == 1
    assert updater.file.read_text() == updater.text("first")
    assert updater.run()[1]["result"] == "done" and updater.file.read_text() == updater.text("second")
    assert updater.log.read_text() == "daemon-reload\n" and updater.former.read_text() == updater.text("first")
    assert updater.run() == (0, None)


def test_units_that_systemd_did_not_read_before_a_cut_are_read(updater):
    (updater.computer.dir / "loaded").write_text("the former ones")
    assert updater.run()[1]["result"] == "done" and updater.log.read_text() == "daemon-reload\n"
    assert updater.run() == (0, None) and not updater.former.exists()


@pytest.mark.parametrize("fault", [
    "def judge(*_): {}.nothing_like_it",                        # after a change was begun
    "def judge(*_): os.kill(os.getpid(), 9)",                   # the same, ended from outside
    "def download(*_): 1 / 0",                                  # a look finds its bundle there
    "def settle(real=settle): real(); '--prove' in sys.argv or 1 / 0",
    "def renew(*_): 1 / 0",
])
def test_a_fault_that_a_look_does_not_show_ends_with_the_next_release(updater, fault):
    updater.install("second", fault=fault)
    assert updater.run()[1]["result"] == "done" and updater.has("second")
    updater.install("third", version="1.2.0")
    said = [updater.start() for _ in range(4)]
    assert updater.has("third") and updater.start()[0] == 0
    assert any("the new one failed" in s.get("updater", {}).get("why", "") for _, s in said) or "renew" in fault
    state = json.loads((mi.STATE / "state.json").read_text())["programs"]["vswitcher"]
    assert state["trying"] is None and os.readlink(updater.computer.link) in ("vswitcher-v1.1.0", "vswitcher-v1.2.0")


def test_when_the_former_one_fails_too_it_ends(updater):
    updater.install("second", fault="def run(look, *_): return 1 / 0 if not look else 0")
    updater.file.write_text(updater.text("second", "def run(*_): 1 / 0"))
    updater.former.write_text(updater.text("first", "def run(*_): 1 / 0"))
    done = subprocess.run([sys.executable, str(updater.file)], check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and done.stderr.count("ZeroDivisionError") >= 2


def test_a_release_that_comes_during_the_proof_is_no_fault_of_the_new_program(updater, monkeypatch):
    updater.install("second")
    asked = []

    def ask(*_):
        asked.append(1)
        if len(asked) == 2:     # the bundle is here, the proof comes next
            shutil.rmtree(updater.computer.offer)
    monkeypatch.setattr(mi, "ask", ask)
    assert updater.run()[1]["result"] == "done" and len(asked) == 2


def test_a_computer_that_left_the_list_keeps_what_it_has(updater):
    updater.computer.listed = "another | https://example.com/candidate\n"
    updater.install("second")
    assert updater.run() == (0, None) and updater.file.read_text() == updater.text("first")
    assert (updater.fs / "etc/mediabox/install.json").exists()


@pytest.fixture
def cam5(tmp_path, monkeypatch):
    """Which relay of shading is pinned depends on the computer."""
    (tmp_path / "cam5.json").write_text('{"name": "cam5"}')
    monkeypatch.setattr(mi, "MACHINE", tmp_path / "cam5.json")


def test_each_computer_reads_its_own_pin_of_the_relay(cam5):
    tags = [re.search("TAG=v(.*)", (REPO / "scripts" / f"shading-release{x}.pin").read_text())[1] for x in ("-rest", "")]
    assert mi.pinned(REPO, "bkshading-relay") == tags[0] != tags[1]
    mi.MACHINE.write_text('{"name": "cam99"}')
    assert mi.pinned(REPO, "bkshading-relay") == tags[1]


def test_the_pins_of_this_tree_are_read(cam5):
    for program, about in mi.PROGRAMS.items():
        if "bundled" in about:
            continue
        assert mi.pinned(REPO, program)     # the sha256 of a small program is proved by its own fetch
        assert "contract" in about or mi.pin_value(REPO, program, "sha256", "([0-9a-f]{64})")


# --- the bundle and the install on a computer ---------------------------------------------------------------------


def test_the_bundle_of_a_commit_is_what_the_program_installs_from(tmp_path, monkeypatch, cam5):
    build, binary = ["bash", str(REPO / "scripts/mediabox-box-bundle.sh")], tmp_path / "built"
    for text in (None, b"", b"not a program"):      # no bundle without the machine service of its run
        if text is not None:
            binary.write_bytes(text)
        assert subprocess.run([*build, str(tmp_path / "none"), str(binary)], check=False, capture_output=True).returncode
        assert not (tmp_path / "none" / mi.BUNDLE).exists()
    assert subprocess.run([*build, str(tmp_path / "none")], check=False, capture_output=True).returncode
    binary.write_bytes(b"\x7fELF built by this run")
    for d in ("a", "b"):
        subprocess.run([*build, str(tmp_path / d), str(binary)], check=True)
    assert (tmp_path / "a" / mi.BUNDLE).read_bytes() == (tmp_path / "b" / mi.BUNDLE).read_bytes()
    monkeypatch.setattr(mi, "STATE", tmp_path / "state")
    (tmp_path / "state/bundles").mkdir(parents=True)
    monkeypatch.setattr(mi, "RUN", tmp_path)
    monkeypatch.setattr(mi, "ask", lambda *_: None)
    got = mi.fetch_bundle((tmp_path / "a").as_uri(), "", "")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()
    assert got.name == head
    for program in mi.PROGRAMS:
        assert mi.pinned(got, program)
    assert (got / "bin/mediabox-status").read_bytes() == binary.read_bytes()
    mi.fetch_archive(got, "mediabox-status", "", "cam5")
    (got / "bin/mediabox-status").write_bytes(b"\x7fELF another")
    with pytest.raises(mi.No, match="not hold mediabox-status whole"):
        mi.fetch_archive(got, "mediabox-status", "", "cam5")
    (got / "bin/mediabox-status").unlink()
    assert mi.pinned(got, "mediabox-status") is None       # a bundle from before is still a way back for the others
    assert (got / "scripts/mediabox-install-rows.sh").exists() and (got / "systemd/vswitcher-page-app.service").exists()


def test_both_workflows_put_the_binary_of_their_own_run_into_the_bundle():
    ci, release = (yaml.safe_load((REPO / f".github/workflows/{n}.yml").read_text())["jobs"] for n in ("ci", "release"))
    built = next(s["with"] for s in ci["build"]["steps"] if (s.get("with") or {}).get("name") == "mediabox-status-linux-amd64")
    assert built["path"].endswith("/mediabox-status") and "build" in ci["candidate"]["needs"]
    for job in (ci["candidate"], release["build-helpers"]):
        got = next(s for s in job["steps"] if (s.get("with") or {}).get("name") == "mediabox-status-linux-amd64")
        assert set(got["with"]) == {"name", "path"}, "of this run, no other"
        assert any("mediabox-box-bundle.sh" in s.get("run", "") and f"{got['with']['path']}/mediabox-status" in s["run"] for s in job["steps"])
    files = next(s["with"]["files"] for j in release.values() for s in j["steps"] if "files" in (s.get("with") or {}))
    assert f"inputs.tag && 'artifacts/{mi.BUNDLE}*'" in files


def _lib(tmp_path, call):
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "systemctl").write_text('#!/bin/sh\necho "$*" >> "$CALLS"\n')
    (stub / "systemctl").chmod(0o755)
    env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls"),
           "MEDIABOX_INSTALL_ROOT": str(tmp_path / "fs")}
    return subprocess.run(["bash", "-c", f'set -euo pipefail; . "{REPO}/scripts/lib/mediabox-install.sh"; {call}'],
                          env=env, check=True, capture_output=True, text=True).stdout


def test_only_a_computer_of_the_list_gets_it_and_leaving_the_list_takes_it_off(tmp_path):
    (tmp_path / "fs").mkdir()
    assert _lib(tmp_path, f'mediabox_install_grade_row "{REPO}" strih-snv').startswith("FAIL|")
    _lib(tmp_path, f'mediabox_install_setup "{REPO}" strih-snv')
    config = json.loads((tmp_path / "fs/etc/mediabox/install.json").read_text())
    assert config["bundle"].endswith("/candidate") and config["may_change"] == "https://dcontroller.newlevel.media/api/may-change"
    assert "enable mediabox-install.timer\nrestart mediabox-install.timer" in (tmp_path / "calls").read_text()
    assert _lib(tmp_path, f'mediabox_install_grade_row "{REPO}" strih-snv').startswith("OK|")
    assert _lib(tmp_path, f'mediabox_install_grade_row "{REPO}" strih-pp').startswith("FAIL|")
    _lib(tmp_path, f'mediabox_install_setup "{REPO}" strih-pp')
    assert not (tmp_path / "fs/etc/mediabox/install.json").exists()
    assert "disable --now mediabox-install.timer" in (tmp_path / "calls").read_text()
    assert _lib(tmp_path, f'mediabox_install_grade_row "{REPO}" strih-pp').startswith("NOTE|")


@pytest.mark.parametrize("box,program", [("strih-snv", "vswitcher"), ("stream-snv", "streamer")])
def test_the_rows_of_this_tree_are_the_graders_own(tmp_path, box, program):
    """The real script with the real libs: on a computer where nothing is installed every row of the program fails."""
    got = subprocess.run(["bash", str(REPO / "scripts/mediabox-install-rows.sh"), "grade", program, box, os.environ.get("USER", "root"),
                          str(tmp_path)], check=True, capture_output=True, text=True, timeout=120).stdout.splitlines()
    assert any(r.startswith(f"FAIL|({program}-release)") for r in got)
    assert all(r.split("|")[0] in ("OK", "FAIL", "NOTE") for r in got)
    assert mi.not_well(program, "1.0.0", {**STATUS, "version": "1.0.0"}, got)
