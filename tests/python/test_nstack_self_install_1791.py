"""Issue 1791, step 3e -- the library of nstack comes by itself: the key of the computer, the fetch, the swap, the way back.

The run, the rows, git and ssh-keygen are real, and so is the repository it fetches from, on this disk. Fake are ssh (it takes
the place of GitHub: it knows the registered keys and serves that repository), systemctl with the processes, mount, findmnt, sync.
"""
import getpass
import hashlib
import os
import re
import shutil
import subprocess
import sys

import pytest
from test_cambox_self_install_1791 import REPO, WINDOW, Camera, mi
from test_cambox_self_install_1791 import STUBS as CAMERA_STUBS

REAL = dict(mi.PROGRAMS)
STUBS = {
    **CAMERA_STUBS,
    "ssh": '''echo "$*" >> "$FAKE/ssh"
[ ! -e "$FAKE/port22-closed" ] || [[ "$*" == *443* ]] || { echo "connect to host github.com port 22: Connection refused" >&2; exit 255; }
for a; do case "$a" in UserKnownHostsFile=*) [ -s "${a#*=}" ] || { printf 'Host key verification failed.\n' >&2; exit 255; } ;; esac; done
while [ "$1" != -i ]; do shift; done
grep -qxF "$(ssh-keygen -y -f "$2" | cut -d' ' -f1,2)" "$FAKE/registered" 2>/dev/null || { echo "git@github.com: Permission denied (publickey)." >&2; exit 255; }
exec git-upload-pack "$FAKE/remote"''',
    # the kernel: a file that lost its name is `(deleted)` for who has it loaded
    "mv": 'case "${*: -1}" in */libnstack.so) for m in "$FAKE"/proc/*/maps; do [ ! -s "$m" ] || sed -i "s/so$/so (deleted)/" "$m"; done ;; esac; exec /usr/bin/mv "$@"',
    "systemctl": '''[ "$1" != --user ] || shift
echo "$* root=$(cat "$FAKE/root")" >> "$FAKE/calls"
lib="$FAKE/disk/usr/lib/nstack/libnstack.so"
name() { n="${1%%.*}"; n="${n%-engine}"; d="$FAKE/proc/$(printf %s "$n" | cksum | cut -d' ' -f1)"; }
begin() {
  name "$1"; rm -rf "$d" "$FAKE/failed-$n"
  if grep -qs dies "$lib"; then touch "$FAKE/failed-$n"; return; fi
  mkdir -p "$d"; ln -s "$(cat "$FAKE/exe-$n")" "$d/exe"
  if grep -qs bad "$lib"; then : > "$d/maps"; else echo "7f00-7f01 r-xp 0 08:02 1 $lib" > "$d/maps"; fi
}
case "$1" in
  show) name "${*: -1}"; if [ -e "$FAKE/failed-$n" ]; then echo failed; elif [ -d "$d" ]; then echo active; else echo inactive; fi ;;
  stop) shift; if [ -e "$FAKE/cut" ]; then rm "$FAKE/cut"; name "$1"; rm -rf "$d"; kill -9 "$PPID" "$(cat "$FAKE/pid")"; fi; for u; do name "$u"; rm -rf "$d"; done ;;
  start | restart) shift; for u; do case "$u" in vswitcher-*) ;; *) begin "$u" ;; esac; done ;;
esac''',
}


def library(version, more=""):
    return f"\x7fELF nstack {version} ({hashlib.sha1(version.encode()).hexdigest()[:12]}) {more}\n"


class Sick(dict):
    """vcapture, sick while the newest library lies there."""

    def __init__(self, box):
        super().__init__()
        self.box = box

    def get(self, *_):
        return ["it receives nothing"] if self.box.has() == "0.7.7" else []


class Box(Camera):
    NAME, STUBS = "cam9", STUBS
    BUNDLED = ("mediabox-install-rows.sh", "lib", "strih-boxes", "github-known-hosts")

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.lib, self.key = self.disk / "usr/lib/nstack/libnstack.so", self.disk / "etc/mediabox/nstack_read"
        self.air = {"stream": {"live": "no"}, "recording": {"active": False}}
        self.lib.parent.mkdir(parents=True)
        self.lib.write_text(library("0.6.0", "put here by hand"))
        home = tmp_path / "home"
        for name, exe in {"vcapture": self.bin, "vdisplay": self.bin.parent / "vdisplay", "vswitcher": home / ".local/lib/vswitcher-v1/bin/e"}.items():
            (tmp_path / f"exe-{name}").write_text(str(exe))
        monkeypatch.setenv("NSTACK_PROC", str(tmp_path / "proc"))
        self.names |= {"HOME": str(home), "USER": getpass.getuser(),
                       "PROGRAMS": {**self.names["PROGRAMS"], "nstack": {**REAL["nstack"], "library": str(self.lib)}}}
        for name in ("HOME", "USER", "PROGRAMS"):
            monkeypatch.setattr(mi, name, self.names[name])
        self.git("init", "-q", "--bare", str(tmp_path / "remote"))

    @staticmethod
    def git(*args, **how):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True, **how).stdout.strip()

    def offer(self, version, more="", sha=None, says=None):
        """A release of nstack as its own job lays it down, and a bundle that pins it."""
        text, at = library(says or version, more), ["--git-dir", str(self.dir / "remote")]
        blob = self.git(*at, "hash-object", "-w", "--stdin", input=text)
        tree = self.git(*at, "mktree", input=f"100644 blob {blob}\tlibnstack.so\n")
        commit = self.git(*at, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit-tree", tree, "-m", version)
        self.git(*at, "update-ref", f"refs/tags/dist/v{version}", commit)
        sha = sha or hashlib.sha256(text.encode()).hexdigest()
        self.release("1.1.0", tree=version + more, pins=[("nstack-release.pin", f"NSTACK_RELEASE_TAG=v{version}\nNSTACK_LINUX_AMD64_SHA256={sha}\n")])

    def register(self):
        (self.dir / "registered").write_text(" ".join((self.key.parent / "nstack_read.pub").read_text().split()[:2]) + "\n")

    def start(self, *programs):
        for p in programs:
            subprocess.run([str(self.dir / "stub/systemctl"), "start", f"{p}.service"], check=True)
        self.changed()

    def runs(self):
        return "1.1.0"

    def page(self, path):
        if path == "/vswitcher/api/v1/state":
            return self.air, 200
        if path == "/vswitcher/api/status":
            return {"version": "1.0.0", "state": "on", "health": "ok", "problems": []}, 200
        return ([], 200) if path == "/vswitcher/api/v1/cameras" else ({}, 404)

    def changed(self):
        return [c for c in self.calls() if not c.startswith(("show", "daemon", "reset-failed"))]

    def process(self):
        (only,) = (self.dir / "proc").iterdir()
        return only

    def has(self):
        return mi.installed("nstack")

    def ready(self):
        """The key is made and registered, and what the computer knows lies on its disk."""
        self.run("nstack")
        self.register()
        self.changed()
        self.holds.clear()


@pytest.fixture
def camera(tmp_path, monkeypatch):
    c = Box(tmp_path, monkeypatch)
    c.bin.write_text(c.program("1.1.0"))
    c.bin.chmod(0o755)
    c.start("vcapture")
    c.offer("0.7.6")
    subprocess.run([str(tmp_path / "stub/mount"), "-o", "remount,ro", "/"], check=True)
    c.changed()
    yield c
    c.close()


@pytest.fixture
def strih(tmp_path, monkeypatch):
    monkeypatch.setattr(Box, "NAME", "strih-snv")
    s = Box(tmp_path, monkeypatch)
    wants = tmp_path / "home/.config/systemd/user/default.target.wants"
    wants.mkdir(parents=True)
    (wants / "vswitcher.target").symlink_to("../vswitcher.target")
    nstack = mi.PROGRAMS["nstack"]
    monkeypatch.setattr(mi, "PROGRAMS", {"vswitcher": {"url": f"{s.url}/vswitcher", "target": "vswitcher.target"}, "nstack": nstack})
    s.start("vswitcher")
    s.offer("0.7.6")
    yield s
    s.close()


def test_the_key_is_made_once_and_its_private_half_is_nowhere_else(camera, capfd):
    rc, said = camera.run("nstack")
    public = (camera.disk / "etc/mediabox/nstack_read.pub").read_text().strip()
    assert (rc, said["result"]) == (0, "waits") and public in said["why"] and public.endswith(" mediabox cam9")
    assert camera.key.stat().st_mode & 0o777 == 0o600 and camera.has() == "0.6.0"
    assert camera.changed() == WINDOW * 2           # the key, and what the computer knows
    secret = camera.key.read_text()
    camera.run("nstack")
    camera.register()
    assert camera.run("nstack")[1]["result"] == "done" and camera.key.read_text() == secret
    lines = [x for x in secret.splitlines() if "KEY" not in x]
    places = [f for f in camera.dir.rglob("*") if f.is_file() and f != camera.key]
    for text in ["".join(capfd.readouterr()), *(f.read_bytes().decode(errors="replace") for f in places)]:
        assert not [x for x in lines if x in text]
    assert not (camera.key.parent / "nstack_read.new").exists()


def test_a_key_nobody_registered_waits_without_dcontroller_and_the_others_go_on(camera, monkeypatch):
    camera.run("nstack")
    camera.changed()
    monkeypatch.setattr(mi, "ask", lambda *_: pytest.fail("dcontroller was asked"))
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.changed(), camera.holds) == (0, "waits", [], [])
    assert said["why"].startswith("GitHub does not know the key of this computer yet") and "error" not in camera.last()


def test_the_others_go_on_while_it_waits(camera):
    camera.run("nstack")
    camera.release("1.2.0", pins=[("nstack-release.pin", f"NSTACK_RELEASE_TAG=v0.7.7\nNSTACK_LINUX_AMD64_SHA256={'0' * 64}\n")])
    camera.runs = lambda: "1.2.0" if "1.2.0" in camera.bin.read_text() else "1.1.0"
    assert camera.run("vcapture")[1]["result"] == "done"
    camera.register()
    assert camera.run("nstack")[1]["why"] == "nstack has no release v0.7.7 for git"


def test_a_computer_without_git_or_host_keys_says_so(camera, monkeypatch):
    camera.run("nstack")
    tools = camera.dir / "tools"
    tools.mkdir()
    for d in ("/usr/bin", "/bin"):
        for f in os.scandir(d):
            if not f.name.startswith("git") and not (tools / f.name).is_symlink():
                (tools / f.name).symlink_to(f.path)
    for bundle in (mi.STATE / "bundles").iterdir():
        (bundle / "scripts/github-known-hosts").unlink()
    assert camera.run("nstack")[1]["why"] == "GitHub cannot be reached with git: Host key verification failed."
    monkeypatch.setenv("PATH", f"{camera.dir / 'stub'}:{tools}")
    rc, said = camera.run("nstack")
    assert (rc, said["result"]) == (0, "waits") and said["why"].startswith("git is not installed on this computer; its key: ssh-ed25519 ")


@pytest.mark.parametrize("fault", ["another sha256", "another version"])
def test_a_library_that_is_not_the_pinned_one_changes_nothing(camera, fault):
    camera.ready()
    camera.offer("0.7.7", **({"sha": "0" * 64} if fault == "another sha256" else {"says": "0.7.8"}))
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.has(), camera.holds) == (0, "waits", "0.6.0", [])
    assert ("is not the pinned one" if fault == "another sha256" else "does not say that it is this version") in said["why"]
    assert not [c for c in camera.changed() if "service" in c] and not (mi.STATE / "archives/nstack/v0.7.7").exists()


@pytest.mark.parametrize("also", [[], ["vdisplay"]])
def test_a_swap_stops_who_has_it_loaded_and_starts_it_on_a_read_only_root(camera, also):
    camera.ready()
    camera.start(*also)
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.has()) == (0, "done", "0.7.6"), said
    units = " ".join(f"{p}.service" for p in ["vcapture", *also])
    assert camera.changed() == [*WINDOW, "-o remount,rw /", f"stop {units} root=rw", "-o remount,ro /", f"start {units} root=ro", *WINDOW]
    assert camera.holds == ["take", "give"] and not (mi.RUN / "window").exists() and not list(camera.disk.rglob("*.new"))
    camera.run("nstack")
    assert camera.last()["programs"]["nstack"]["why"] == "right" and camera.changed() == []


def test_github_is_reached_with_our_host_keys_only_and_over_443_too(camera):
    camera.ready()
    (camera.dir / "ssh").unlink()
    (camera.dir / "port22-closed").touch()
    assert camera.run("nstack")[1]["result"] == "done"
    calls = (camera.dir / "ssh").read_text().splitlines()
    for need in ("-F /dev/null", "IdentitiesOnly=yes", "IdentityAgent=none", "BatchMode=yes", "StrictHostKeyChecking=yes",
                 "GlobalKnownHostsFile=/dev/null", "ConnectTimeout=10", "/scripts/github-known-hosts"):
        assert all(need in c for c in calls), need
    for name in ("github.com", "[ssh.github.com]:443"):
        found = subprocess.run(["ssh-keygen", "-F", name, "-f", str(REPO / "scripts/github-known-hosts")], check=True, capture_output=True, text=True)
        assert len(re.findall("^github.com,", found.stdout, re.MULTILINE)) == 3


@pytest.mark.parametrize("fault", ["bad", "dies", "sick"])
def test_a_bad_library_goes_back_without_the_network_to_the_one_found_here(camera, fault):
    camera.ready()
    before = camera.lib.read_bytes()
    camera.offer("0.7.7", fault)
    if fault == "sick":
        camera.sick = Sick(camera)
    camera.on_take = lambda: shutil.rmtree(camera.dir / "remote")
    rc, said = camera.run("nstack")
    assert (rc, said["result"]) == (1, "back"), said
    assert camera.lib.read_bytes() == before and (camera.process() / "maps").read_text().endswith("libnstack.so\n")
    assert (camera.dir / "root").read_text() == "ro\n"
    assert "not tried again" in camera.run("nstack")[1]["why"]
    assert camera.on_disk("nstack")["good"].endswith("-found")


def test_a_cut_in_the_middle_is_undone_without_the_network(camera):
    camera.ready()
    good = mi.judge
    mi.judge = lambda *_: (_ for _ in ()).throw(KeyboardInterrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            camera.run("nstack")
    finally:
        mi.judge = good
    assert camera.has() == "0.7.6" and camera.on_disk("nstack")["trying"]
    (camera.dir / "registered").unlink()
    camera.offer("0.7.7")
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.has()) == (1, "back", "0.6.0") and "cut off" in said["why"]


def test_a_run_killed_with_the_root_open_and_the_camera_stopped_is_undone(camera):
    camera.ready()
    (camera.dir / "cut").touch()
    code = f"import os, mediabox_install as m\nfrom pathlib import PosixPath\nopen({str(camera.dir / 'pid')!r}, 'w').write(str(os.getpid()))\n"
    code += "".join(f"m.{n} = {v!r}\n" for n, v in camera.names.items()) + "m.main([])"
    died = subprocess.run([sys.executable, "-c", code], cwd=REPO / "scripts", check=False, capture_output=True, text=True)
    assert died.returncode == -9, died.stderr
    assert (camera.dir / "root").read_text() == "rw\n" and not list((camera.dir / "proc").iterdir())
    (camera.dir / "registered").unlink()
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.has()) == (1, "back", "0.6.0"), said
    assert camera.process() and (camera.dir / "root").read_text() == "ro\n"


def test_nothing_starts_while_the_root_does_not_close(camera):
    camera.ready()
    real = mi.put

    def held(*args):
        (camera.dir / "busy").touch()
        return real(*args)
    mi.put = held
    try:
        assert camera.run("nstack")[1]["result"] == "broken"
    finally:
        mi.put = real
    assert not [c for c in camera.changed() if c.startswith("start")] and not list((camera.dir / "proc").iterdir())
    (camera.dir / "busy").unlink()
    assert camera.run("nstack")[1]["result"] == "back"
    assert camera.process() and "start vcapture.service root=ro" in camera.changed()


def test_a_screen_that_is_broken_by_itself_is_no_fault_of_the_library(camera):
    camera.ready()
    (camera.dir / "failed-vdisplay").touch()
    assert camera.run("nstack")[1]["result"] == "done"
    assert not [c for c in camera.changed() if "vdisplay" in c]


def test_one_that_was_switched_off_after_a_change_is_not_started_by_the_next(camera):
    camera.ready()
    assert camera.run("nstack")[1]["result"] == "done"
    shutil.rmtree(camera.process())
    camera.changed()
    camera.offer("0.7.7")
    assert camera.run("nstack")[1]["result"] == "done" and camera.has() == "0.7.7"
    assert not [c for c in camera.changed() if "service" in c]


def test_a_program_that_runs_on_the_former_file_is_no_way_back_and_one_that_failed_waits(camera):
    camera.ready()
    camera.lib.parent.chmod(0o755)      # the setup laid the file while vcapture ran
    camera.lib.write_text(library("0.7.6"))
    (camera.process() / "maps").write_text(f"7f00-7f01 r-xp 0 08:02 1 {camera.lib} (deleted)\n")
    _, said = camera.run("nstack")
    assert said["result"] == "none" and "still runs on the former one" in said["why"]
    shutil.rmtree(camera.process())
    (camera.dir / "failed-vcapture").touch()
    assert camera.run("nstack")[1]["why"] == "vcapture does not run"


def test_a_kept_library_that_lost_its_bytes_is_fetched_again(camera):
    camera.ready()
    bundle = mi.fetch_bundle((camera.dir / "offer").as_uri(), camera.url + "/may", camera.NAME)
    mi.prepare(bundle, "nstack", camera.url + "/may", camera.NAME)
    kept = mi.STATE / "archives/nstack/v0.7.6/libnstack.so"
    whole = kept.read_bytes()
    kept.write_bytes(b"")
    mi.prepare(bundle, "nstack", camera.url + "/may", camera.NAME)
    assert kept.read_bytes() == whole


def test_the_right_library_put_there_by_hand_still_gets_a_key(camera):
    camera.lib.parent.chmod(0o755)
    camera.lib.write_text(library("0.7.6"))
    assert camera.run("nstack")[1]["result"] == "good" and camera.key.exists()


@pytest.mark.parametrize("off", ["it is off", "it has no NDI"])
def test_a_program_that_does_not_have_it_loaded_is_not_touched(camera, off):
    camera.ready()
    if off == "it is off":
        shutil.rmtree(camera.process())
    else:
        (camera.process() / "maps").write_text("")
    rc, said = camera.run("nstack")
    assert (rc, said["result"], said["runs"], camera.has()) == (0, "done", "0.7.6", "0.7.6"), said
    assert camera.changed() == WINDOW * 3
    assert camera.run("nstack")[1]["why"] == "right, and judged when it runs"
    camera.start("vcapture")
    assert camera.run("nstack")[1]["result"] == "good"


def test_a_program_of_the_rig_that_has_it_loaded_keeps_the_root_closed(camera):
    camera.ready()
    (camera.dir / "exe-painter").write_text("/run/frame-probe")
    camera.start("painter")
    rc, said = camera.run("nstack")
    assert (rc, said["result"], camera.has()) == (0, "waits", "0.6.0") and "TEST has the library loaded" in said["why"]


def test_the_strih_restarts_its_chosen_program_and_not_on_the_air(strih):
    strih.ready()
    strih.air["recording"]["active"] = True
    rc, said = strih.run("nstack")
    assert (rc, said["result"], strih.has(), strih.holds) == (0, "waits", "0.6.0", []) and strih.changed() == []
    strih.air["recording"]["active"] = False
    rc, said = strih.run("nstack")
    assert (rc, said["result"], strih.has()) == (0, "done", "0.7.6"), said
    assert strih.changed() == ["restart vswitcher-server.service vswitcher-tray.service vswitcher.target root=rw"]
    strih.offer("0.7.7", "dies")
    assert strih.run("nstack")[1]["result"] == "back" and strih.has() == "0.7.6"
    assert (strih.process() / "maps").read_text().endswith("libnstack.so\n")


def test_the_setup_makes_the_key_and_lays_the_library_and_verify_reads_it(strih):
    tree = strih.dir / "tree"
    shutil.copytree(REPO / "scripts/lib", tree / "scripts/lib")
    shutil.copy(REPO / "scripts/github-known-hosts", tree / "scripts")
    sha = hashlib.sha256(library("0.7.6").encode()).hexdigest()
    (tree / "scripts/nstack-release.pin").write_text(f"NSTACK_RELEASE_TAG=v0.7.6\nNSTACK_LINUX_AMD64_SHA256={sha}\n")

    def call(text):
        return subprocess.run(["bash", "-c", f'set -euo pipefail; . "{tree}/scripts/lib/nstack-release.sh"; {text}'],
                              check=True, capture_output=True, text=True).stdout
    setup, grade = f'nstack_setup "{tree}" strih-snv', f'nstack_grade_row "{tree}"'
    said = call(setup)
    assert "WARN: nstack v0.7.6 is not here yet" in said and (strih.key.parent / "nstack_read.pub").read_text().strip() in said
    assert call(grade).startswith("FAIL|(nstack)") and strih.has() == "0.6.0"
    strih.register()
    assert "is installed" in call(setup) and call(grade).startswith("OK|(nstack)") and "is there" in call(setup)
    assert call(f'{grade} ""').startswith("FAIL|(nstack)")
    strih.lib.unlink()
    assert "is not there" in call(grade)
    strih.run("nstack")
    assert "run the setup" in strih.last()["programs"]["nstack"]["why"]
    assert strih.changed() == []


def test_the_setup_gets_git_also_with_old_package_lists(strih):
    """cam5, 2.1.2027: its lists named a git that the archive no longer had."""
    done = subprocess.run(["bash", "-c", f"""set -euo pipefail
. "{REPO}/scripts/lib/nstack-release.sh"
T="{strih.dir}"
command() {{ [ "$2" != git ] || [ -e "$T/git-is-here" ] || return 1; builtin command "$@"; }}
apt-get() {{ case "$1" in update) touch "$T/lists" ;; install) [ -e "$T/lists" ] || {{ echo "404  Not Found" >&2; return 100; }}; touch "$T/git-is-here" ;; esac; }}
nstack_setup "{REPO}" strih-snv"""], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert (strih.dir / "git-is-here").exists() and strih.key.exists()


def test_the_pin_of_this_tree_is_whole():
    assert mi.pinned(REPO, "nstack") and mi.pin_value(REPO, "nstack", "sha256", "([0-9a-f]{64})")
