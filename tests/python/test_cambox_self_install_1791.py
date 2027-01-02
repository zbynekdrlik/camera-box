"""Issue 1791 -- a camera computer installs the pinned vcapture itself, on a root that is read-only outside one window.

The whole way is real: scripts/mediabox_install.py, the bundle's scripts/mediabox-install-rows.sh and its libraries. The
"disk" is a folder that `mount` (a stand-in, as findmnt, sync and systemctl are) makes writable and read-only again, so a
write outside the window fails as it does on a camera. vcapture is a script that says its version.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import mediabox_install as mi  # noqa: E402

BLACK = "the picture is black (luma p99 3)"
# systemd as far as it knows which files of the updater's units it has read; UNITS = where they lie
UNREAD = '''case "$*" in
  daemon-reload) [ ! -d "${UNITS:-/none}" ] || cat "$UNITS"/mediabox-install.* > "$FAKE/loaded" 2>/dev/null || true ;;
  *NeedDaemonReload*) { cat "${UNITS:-/none}"/mediabox-install.* 2>/dev/null || true; } | cmp -s - "$FAKE/loaded" || echo yes; exit 0 ;;
esac
'''
STUBS = {
    "findmnt": 'echo "$(cat "$FAKE/root"),relatime"',
    "sync": ":",
    "fuser": ":",
    "mount": '''echo "$*" >> "$FAKE/calls"
case "$*" in
  "-o remount,rw /")
    echo rw > "$FAKE/root"; find "$FAKE/disk" -path "$FAKE/disk/state" -prune -o -type d -exec chmod u+w {} +
    [ ! -e "$FAKE/slow" ] || sleep 30 ;;
  "-o remount,ro /")
    [ ! -e "$FAKE/busy" ] || { echo "mount point is busy" >&2; exit 32; }
    echo ro > "$FAKE/root"; find "$FAKE/disk" -path "$FAKE/disk/state" -prune -o -type d -exec chmod a-w {} + ;;
  *) exit 1 ;;
esac''',
    "systemctl": UNREAD + '''echo "$* root=$(cat "$FAKE/root")" >> "$FAKE/calls"
case "$*" in
  "stop vcapture.service") rm -f "$FAKE/runs" ;;
  "reset-failed vcapture.service") rm -f "$FAKE/failed" ;;
  "restart vcapture.service" | "start vcapture.service")
    [ ! -e "$FAKE/failed" ] || { echo "Start request repeated too quickly." >&2; exit 1; }
    if grep -qsF "$("$FAKE/disk/usr/local/bin/vcapture" --version)" "$FAKE/crash"; then
      touch "$FAKE/failed"; rm -f "$FAKE/runs"; exit 0    # the restarts of systemd are used up while it is judged
    fi
    "$FAKE/disk/usr/local/bin/vcapture" --version | sed 's/.* //' > "$FAKE/runs" ;;
esac''',
}


def commit_of(version):
    return hashlib.sha1(version.encode()).hexdigest()


def offered(names):
    """This tree's mediabox_install.py with the places of a test."""
    here = "".join(f"{n} = {v!r}\n" for n, v in names.items())
    source = (REPO / "scripts/mediabox_install.py").read_text()
    return source.replace('if __name__ == "__main__":', f'from pathlib import PosixPath  # noqa\n{here}if __name__ == "__main__":')


class Camera:
    NAME, STUBS = "cam9", STUBS
    BUNDLED = ("mediabox-install-rows.sh", "lib")

    def __init__(self, tmp_path, monkeypatch):
        self.dir, self.disk, self.bin = tmp_path, tmp_path / "disk", tmp_path / "disk/usr/local/bin/vcapture"
        self.problems, self.sick, self.dark, self.may, self.holds = [], {}, set(), True, []
        self.seen, self.on_give, self.on_take = [], lambda: None, lambda: None
        for d in (self.bin.parent, tmp_path / "offer", tmp_path / "stub"):
            d.mkdir(parents=True)
        for name, text in self.STUBS.items():
            (tmp_path / "stub" / name).write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{text}\n")
            (tmp_path / "stub" / name).chmod(0o755)
        self.server = HTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = url = f"http://127.0.0.1:{self.server.server_port}"
        (tmp_path / "machine.json").write_text(json.dumps({"name": self.NAME}))
        (tmp_path / "install.json").write_text(json.dumps({"bundle": (tmp_path / "offer").as_uri(), "may_change": url + "/may"}))
        for name in ("FAKE", "VCAPTURE_CORE_ROOT", "VCAPTURE_WEIGHT_ROOT"):
            monkeypatch.setenv(name, str(tmp_path))
        monkeypatch.setenv("CAMBOX_SELF_ROOT", str(self.disk))
        monkeypatch.setenv("PATH", f"{tmp_path / 'stub'}:{os.environ['PATH']}")
        self.names = {
            "STATE": self.disk / "state", "RUN": tmp_path / "run", "CONFIG": tmp_path / "install.json",
            "MACHINE": tmp_path / "machine.json", "WELL_WITHIN_S": 0.3, "WELL_FOR_S": 0.05, "LOOK_S": 0.05,
            "PROGRAMS": {"vcapture": {**mi.PROGRAMS["vcapture"], "url": url, "file": str(self.bin)}},
        }
        for name, value in self.names.items():
            monkeypatch.setattr(mi, name, value)
        monkeypatch.setattr(mi, "DISK", None)
        self.archives, real = {}, mi.download
        monkeypatch.setattr(mi, "download", lambda u, to: to.write_bytes(self.archives[u]) if u in self.archives else real(u, to))
        (tmp_path / "root").write_text("rw\n")

    def _handler(self):
        camera = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, data, code=200):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                if self.path == f"/may/{camera.NAME}?who=zbynekdrlik/mediabox":
                    return self.answer({"may": camera.may, "why": "an event"})
                if self.path != "/api/status":
                    return self.answer(*camera.page(self.path))
                runs = camera.runs()
                if not runs:
                    return self.answer({}, 503)
                problems = camera.problems + camera.sick.get(runs, [])
                link = "error" if runs in camera.dark else "ok"
                return self.answer({"version": f"{runs}+g{commit_of(runs)[:10]}", "state": "on", "problems": problems,
                                    "health": "error" if problems else "ok", "links": [{"id": "jxs", "health": link}]})

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                camera.holds.append(self.path.rsplit("/", 1)[1])
                if camera.holds[-1] == "take":
                    camera.on_take()
                if camera.holds[-1] == "give":
                    camera.on_give()
                self.answer({"lease": "L1"})
        return Handler

    def runs(self):
        f = self.dir / "runs"
        return f.read_text().split("+")[0].strip() if f.exists() else None

    def program(self, version):
        return f'#!/bin/sh\necho "vcapture {version}+g{commit_of(version)[:10]}"\n'

    def power_on(self, version):
        """A camera as it stands today: VERSION runs, the root is read-only, nothing is known yet."""
        self.bin.write_text(self.program(version))
        self.bin.chmod(0o755)
        (self.dir / "runs").write_text(version)
        subprocess.run([str(self.dir / "stub/mount"), "-o", "remount,ro", "/"], check=True)
        (self.dir / "calls").unlink()

    def reboot(self):
        """Memory is empty, the disk is as it was left, the service runs what lies there."""
        shutil.rmtree(mi.RUN)
        mi.DISK, mi.STATE = None, self.names["STATE"]
        subprocess.run([str(self.dir / "stub/systemctl"), "start", "vcapture.service"], check=True)
        (self.dir / "calls").write_text("")

    def release(self, version, tree="1", pins=()):
        """Offer a bundle (TREE tells two with the same pin apart) with the real scripts, a vcapture that says VERSION, and
        the other PINS (name, or a path in the bundle; text)."""
        tgz = io.BytesIO()
        with tarfile.open(fileobj=tgz, mode="w:gz") as tar:
            self._add(tar, "./vcapture", self.program(version), 0o755)
        url = f"https://github.com/zbynekdrlik/vstack/releases/download/v{version}/vcapture-linux-amd64.tar.gz"
        self.archives[url] = tgz.getvalue()
        pin = (f"CAPTURE_RELEASE_TAG=v{version}\nCAPTURE_RELEASE_COMMIT={commit_of(version)}\n"
               f"CAPTURE_LINUX_SHA256={hashlib.sha256(tgz.getvalue()).hexdigest()}\n")
        bundle = self.dir / "offer" / mi.BUNDLE
        with tarfile.open(bundle, "w:gz", compresslevel=1) as tar:
            self._add(tar, "BUNDLE.json", json.dumps({"commit": commit_of(version + tree), "version": version}))
            self._add(tar, "scripts/capture-release.pin", pin)
            for name, text in pins:
                self._add(tar, name if "/" in name else f"scripts/{name}", text)
            for name in self.BUNDLED:
                tar.add(REPO / "scripts" / name, os.path.normpath(f"scripts/{name}"), filter=lambda i: None if "__pycache__" in i.name else i)
        (self.dir / "offer" / f"{mi.BUNDLE}.sha256").write_text(hashlib.sha256(bundle.read_bytes()).hexdigest())

    @staticmethod
    def _add(tar, path, text, mode=0o644):
        info = tarfile.TarInfo(path)
        info.size, info.mode = len(text), mode
        tar.addfile(info, io.BytesIO(text.encode()))

    def run(self, program="vcapture"):
        rc = mi.main([])
        return rc, self.last()["programs"].get(program)

    def last(self):
        return json.loads((mi.RUN / "last.json").read_text())

    def calls(self):
        f = self.dir / "calls"
        said = f.read_text().splitlines() if f.exists() else []
        f.write_text("")
        return [line for line in said if "is-" not in line and not line.startswith("show")]

    def on_disk(self, program="vcapture"):
        return json.loads((self.disk / "state/state.json").read_text())["programs"][program]

    def close(self):
        self.server.shutdown()
        for d, _, _ in os.walk(self.disk):
            Path(d).chmod(0o755)


WINDOW = ["-o remount,rw /", "-o remount,ro /"]


@pytest.fixture
def camera(tmp_path, monkeypatch):
    c = Camera(tmp_path, monkeypatch)
    c.power_on("1.1.0")
    c.release("1.1.0")
    yield c
    c.close()


def test_the_way_back_survives_that_the_camera_is_switched_off(camera):
    """Poprad's cameras are off most of the week: what was seen well must be on the disk, or no new version is ever taken."""
    assert camera.run()[1]["result"] == "good"
    assert camera.calls() == WINDOW and camera.on_disk()["good"] == commit_of("1.1.01")
    camera.reboot()
    camera.release("1.2.0")
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (0, "done", "1.2.0")


def test_a_new_version_comes_in_windows_and_starts_on_a_read_only_root(camera):
    camera.run()
    camera.calls()
    camera.release("1.2.0")
    assert camera.run()[1]["result"] == "done"
    assert camera.calls() == [*WINDOW, "-o remount,rw /", "stop vcapture.service root=rw", "-o remount,ro /",
                              "reset-failed vcapture.service root=ro", "restart vcapture.service root=ro", *WINDOW]
    assert camera.holds == ["take", "give"]
    assert camera.on_disk() == {"good": commit_of("1.2.01"), "refused": [], "trying": None}
    assert {p.name for p in (camera.disk / "state/archives/vcapture").iterdir()} == {"v1.2.0"}
    assert not list((camera.disk / "state").glob(".*"))


def test_a_release_with_the_same_vcapture_writes_nothing(camera):
    camera.run()
    camera.calls()
    camera.release("1.1.0", tree="2")
    assert camera.run()[1]["result"] == "good"
    assert camera.calls() == []


@pytest.mark.parametrize("fault", ["a new problem", "its link is gone"])
def test_a_version_that_lost_something_goes_back(camera, fault):
    camera.run()
    camera.release("1.2.0")
    if fault == "its link is gone":
        camera.dark.add("1.2.0")
    else:
        camera.sick["1.2.0"] = ["the encoder is too late"]
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (1, "back", "1.1.0")
    assert camera.on_disk()["refused"] == ["1.2.0"] and camera.on_disk()["trying"] is None
    camera.reboot()
    assert "not tried again" in camera.run()[1]["why"]


def test_a_picture_that_was_black_before_is_no_reason_against_a_version(camera):
    camera.problems = [BLACK]
    assert camera.run()[1]["result"] == "good"
    camera.release("1.2.0")
    camera.sick["1.2.0"] = [BLACK.replace("3", "5")]
    camera.problems = [BLACK]
    assert camera.run()[1]["result"] == "done"


def test_a_cut_in_the_middle_is_undone_after_the_start(camera):
    """The current goes while the new version is judged: the disk says what was begun, and the next start goes back."""
    camera.run()
    camera.release("1.2.0")
    code = f"import mediabox_install as m\nfrom pathlib import PosixPath\nm.archives = {camera.archives!r}\nreal = m.download\n"
    code += "m.download = lambda u, to: to.write_bytes(m.archives[u]) if u in m.archives else real(u, to)\n"
    code += "".join(f"m.{n} = {v!r}\n" for n, v in camera.names.items())
    code += "import os, signal\nm.judge = lambda *_: os.kill(os.getpid(), signal.SIGKILL)\nm.main([])"
    died = subprocess.run([sys.executable, "-c", code], cwd=REPO / "scripts", check=False, capture_output=True, text=True)
    assert died.returncode == -9, died.stderr
    assert camera.on_disk()["trying"] == commit_of("1.2.01")
    camera.reboot()
    assert camera.runs() == "1.2.0"
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (1, "back", "1.1.0") and "cut off" in said["why"]
    assert camera.on_disk()["trying"] is None


def test_a_root_that_stays_writable_changes_no_program(camera):
    camera.run()
    camera.release("1.2.0")
    (camera.dir / "busy").touch()
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (1, "waits", "1.1.0")
    assert "could not be written" in said["why"] and "restart vcapture.service root=rw" not in camera.calls()
    assert camera.holds == ["take", "give"]


def test_a_version_that_dies_at_every_start_does_not_keep_the_former_one_from_starting(camera):
    camera.run()
    camera.release("1.2.0")
    (camera.dir / "crash").write_text(camera.program("1.2.0").splitlines()[1].split('"')[1])
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (1, "back", "1.1.0")


def test_a_root_that_did_not_close_is_closed_by_the_next_run_and_told_until_then(camera):
    (camera.dir / "busy").touch()
    for _ in range(2):
        rc, _said = camera.run()
        assert rc == 1 and "could not be written" in camera.last()["error"]
    (camera.dir / "busy").unlink()
    assert camera.run()[0] == 0 and "error" not in camera.last()
    assert (camera.dir / "root").read_text() == "ro\n"


def test_a_root_that_somebody_else_writes_on_is_left_alone(camera):
    camera.run()
    camera.release("1.2.0")
    subprocess.run([str(camera.dir / "stub/mount"), "-o", "remount,rw", "/"], check=True)
    camera.calls()
    rc, said = camera.run()
    assert (said["result"], camera.runs(), camera.calls()) == ("waits", "1.1.0", [])
    assert "somebody" in said["why"]


def test_a_well_version_is_on_the_disk_before_the_hold_is_given_back(camera):
    """An event may begin, or the network go, right after the change; a cut then must not undo a good version."""
    camera.run()
    camera.release("1.2.0")
    camera.on_give = lambda: (camera.seen.append(camera.on_disk()), setattr(camera, "may", False))
    assert camera.run()[1]["result"] == "done"
    assert camera.seen == [{"good": commit_of("1.2.01"), "refused": [], "trying": None}]


def test_what_is_not_on_the_disk_yet_goes_there_without_the_network(camera):
    (camera.dir / "busy").touch()
    camera.run()
    (camera.dir / "busy").unlink()
    (camera.dir / "offer" / f"{mi.BUNDLE}.sha256").unlink()
    camera.run()
    assert camera.on_disk()["good"] == commit_of("1.1.01") and (camera.dir / "root").read_text() == "ro\n"


def test_a_write_that_hangs_ends_as_a_no_and_the_same_run_closes_the_root(camera, monkeypatch):
    camera.run()
    camera.release("1.2.0")
    (camera.dir / "slow").touch()
    monkeypatch.setattr(mi, "INSTALL_S", 2)
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (0, "waits", "1.1.0") and "TimeoutExpired" in said["why"]
    assert (camera.dir / "root").read_text() == "ro\n" and camera.on_disk()["trying"] is None
    (camera.dir / "slow").unlink()
    monkeypatch.setattr(mi, "INSTALL_S", 180)
    assert camera.run()[1]["result"] == "done" and (camera.dir / "root").read_text() == "ro\n"


def test_a_file_that_does_not_start_is_replaced(camera):
    camera.run()
    camera.bin.parent.chmod(0o755)
    camera.bin.write_text("")
    camera.bin.parent.chmod(0o555)
    (camera.dir / "runs").unlink()
    rc, said = camera.run()
    assert (rc, said["result"], camera.runs()) == (0, "done", "1.1.0")


def test_a_camera_whose_links_are_all_down_is_no_way_back(camera):
    camera.dark.add("1.1.0")
    rc, said = camera.run()
    assert said["result"] == "none" and "no link" in said["why"]


def test_while_dcontroller_says_no_the_disk_is_not_touched(camera):
    camera.run()
    camera.calls()
    camera.release("1.2.0")
    camera.may = False
    camera.run()
    assert camera.calls() == [] and camera.runs() == "1.1.0"


def test_it_comes_onto_a_camera_in_one_window_and_is_graded(camera, monkeypatch):
    monkeypatch.setenv("MEDIABOX_INSTALL_ROOT", str(camera.disk))
    got = subprocess.run(["bash", str(REPO / "scripts/mediabox-install-rows.sh"), "self", "cam5"], check=True,
                         capture_output=True, text=True).stdout
    assert "cam5 installs the pinned versions itself" in got
    assert camera.calls() == ["-o remount,rw /", "daemon-reload root=rw", "enable mediabox-install.timer root=rw",
                              "-o remount,ro /", "restart mediabox-install.timer root=ro"]
    grade = f'. "{REPO}/scripts/lib/mediabox-install.sh"; mediabox_install_grade_row "{REPO}" cam5'
    row = subprocess.run(["bash", "-c", grade], check=True, capture_output=True, text=True).stdout
    assert row.startswith("OK|(self-install)")


def test_the_program_itself_comes_in_a_window_of_ours_and_starts_nothing(camera, monkeypatch):
    """It runs while it is replaced, out of mediabox-install.service: no unit is restarted or enabled."""
    monkeypatch.setenv("MEDIABOX_INSTALL_ROOT", str(camera.disk))
    monkeypatch.setenv("UNITS", str(camera.disk / "etc/systemd/system"))
    monkeypatch.setattr(Camera, "BUNDLED", (*Camera.BUNDLED, "../systemd"))
    camera.run()
    assert "updater" not in camera.last()           # its bundle does not carry this program
    text = offered(camera.names)
    pins = [("mediabox_install.py", text), ("mediabox-install-boxes.txt", "cam9 | https://example.com/candidate\n")]
    camera.release("1.1.0", tree="2", pins=pins)
    camera.calls()
    assert camera.run()[0] == 0 and camera.last()["updater"]["result"] == "done"
    assert camera.calls() == ["-o remount,rw /", "daemon-reload root=rw", "-o remount,ro /"]
    assert (camera.disk / "usr/local/sbin/mediabox-install").read_text() == text
    assert not (mi.RUN / "window").exists() and not list(camera.disk.rglob("*.new"))
    camera.run()
    assert "updater" not in camera.last() and camera.calls() == []
    camera.release("1.1.0", tree="3", pins=[("mediabox_install.py", text + "# next\n"), pins[1]])
    (camera.dir / "root").write_text("rw\n")
    assert camera.run()[0] == 1 and "could not be written" in camera.last()["updater"]["why"]      # somebody is at work
    assert (camera.disk / "usr/local/sbin/mediabox-install").read_text() == text
