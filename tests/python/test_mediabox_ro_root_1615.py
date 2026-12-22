"""Issue 1615 -- a media box is pulled from the mains, so its system disk is read-only like a camera's.

What its services write stays on the journal partition (scripts/mediabox-keep.sh). The real on-box program and the real
keep script run here on a fake root; a ro remount really takes the write bit off (vdisplay_install_fakes_1598.RO_MOUNT).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "mediabox-ro-root.sh"
CLI = REPO / "scripts" / "mediabox-ro-root.sh"
sys.path.insert(0, str(Path(__file__).parent))
import vdisplay_install_fakes_1598 as V  # noqa: E402

# besiedka's own, read 16.12.2026
FSTAB = """UUID=f935292d / ext4 errors=remount-ro 0 1
UUID=4289-8D86 /boot/efi vfat ro,nofail,umask=0077 0 2
tmpfs /var/cache tmpfs defaults,noatime,nosuid,nodev,mode=0755,size=512M 0 0
LABEL=cambox-journal /var/log/journal ext4 rw,nofail,noatime,nosuid,nodev 0 2
"""
SERVICES = "vdisplay dlisten dsync mediabox-status"
SYSTEMCTL = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]; p = st + "/units.json"; u = json.load(open(p))
a = [x for x in sys.argv[1:] if not x.startswith("-")]
if a[0] not in ("is-enabled", "is-active"): open(st + "/log", "a").write("systemctl " + " ".join(sys.argv[1:]) + "\n")
if a[0] == "is-enabled":
    v = u.get(a[1], "disabled"); print(v); sys.exit(0 if v == "enabled" else 1)
if a[0] in ("mask", "enable"): u[a[1]] = a[0] + ("ed" if a[0] == "mask" else "d"); json.dump(u, open(p, "w"))
'''
TOOLS = "bash sh touch cat mkdir chmod mv rm cp tr rmdir awk grep dirname".split()


def bash(script, *args, stdin=None):
    return subprocess.run(["bash", "-c", script, "h", *map(str, args)], capture_output=True, text=True, input=stdin)


class Box:
    def __init__(self, tmp, journal="ext4"):
        self.tmp, self.root, self.stub, self.state = tmp, tmp / "root", tmp / "stub", tmp / "state"
        for d in (self.stub, self.state, self.root / "etc/systemd/system", self.root / "etc/vstack", self.root / "usr/local",
                  self.root / "var/lib/vdisplay", self.root / "var/lib/dlisten", self.root / "var/log/journal",
                  self.root / "run"):
            d.mkdir(parents=True)
        (self.root / "etc/fstab").write_text(FSTAB)
        (self.root / "etc/vstack/vdisplay.json").write_text("picked\n")
        (self.state / "units.json").write_text("{}")
        (self.state / "log").write_text("")
        (self.state / "root-options").write_text("rw,relatime\n")
        (self.state / "mounts").write_text("")
        (self.state / "tmp-type").write_text("tmpfs\n")
        self.put("systemctl", f"#!{sys.executable}\n{SYSTEMCTL}")
        self.put("mount", f'#!/bin/bash\nif [ "$1" = --bind ]; then echo "$2 $3" >>"$FAKE_STATE/mounts"; exit 0; fi\n'
                          f'exec "{self.stub}/remount" "$@"\n')
        self.put("remount", f"#!{sys.executable}\n{V.RO_MOUNT}")
        self.put("findmnt", '#!/bin/bash\ncase "$*" in *"OPTIONS /") cat "$FAKE_STATE/root-options" ;;\n'
                            '*" /tmp") cat "$FAKE_STATE/tmp-type" ;;\n'
                            f'*var/log/journal) echo {journal} ;;\n*) grep -q " ${{@: -1}}$" "$FAKE_STATE/mounts" && echo ext4 ;; esac\n')
        self.put("mountpoint", '#!/bin/bash\ngrep -q " $2$" "$FAKE_STATE/mounts"\n')
        for n, body in (("id", "echo 0"), ("hostname", "echo besiedka-test"), ("sync", "exit 0"), ("chown", "exit 0")):
            self.put(n, f"#!/bin/bash\n{body}\n")
        for t in TOOLS:
            (self.stub / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))

    def put(self, name, body):
        (self.stub / name).write_text(body)
        (self.stub / name).chmod(0o755)

    def env(self):
        return {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "FAKE_ROOT": str(self.root), "LC_ALL": "C.UTF-8",
                "MEDIABOX_KEEP_ROOT": str(self.root)}

    def run(self, mode):
        prog = bash('MEDIABOX_RO_ROOT_PREFIX="$2"; . "$1"; mediabox_ro_root_program "$3" besiedka "$4" "$5"',
                    LIB, self.root, mode, SERVICES, REPO)
        assert prog.returncode == 0, prog.stderr
        return subprocess.run(["bash", "-c", prog.stdout], capture_output=True, text=True, env=self.env())

    def keep(self):
        return subprocess.run(["sh", str(REPO / "scripts/mediabox-keep.sh")], capture_output=True, text=True, env=self.env())

    def log(self):
        return (self.state / "log").read_text().splitlines()


def test_the_fstab_gets_a_read_only_root_and_keeps_every_other_line():
    r = bash('. "$1"; mediabox_ro_fstab', LIB, stdin=FSTAB)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines[0] == "UUID=f935292d / ext4 ro 0 1"
    assert lines[1:4] == FSTAB.splitlines()[1:]
    assert [ln.split()[1] for ln in lines[4:]] == ["/var/log", "/var/tmp", "/var/spool"], "/var/cache was there"
    assert bash('. "$1"; mediabox_ro_fstab', LIB, stdin=r.stdout).stdout == r.stdout, "a second run changes nothing"


@pytest.mark.parametrize("text,why", [
    (FSTAB.replace("LABEL=cambox-journal", "#LABEL"), "no journal partition"),
    (FSTAB.replace(" / ext4", " /data ext4"), "0 root lines"),
])
def test_a_box_that_could_not_keep_anything_is_refused(text, why):
    r = bash('. "$1"; mediabox_ro_fstab', LIB, stdin=text)
    assert r.returncode == 1 and why in r.stderr and r.stdout == ""


def test_apply_writes_once_starts_nothing_and_a_second_run_changes_nothing(tmp_path):
    box = Box(tmp_path)
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "writable until its next boot" in r.stdout
    assert (box.root / "etc/fstab").read_text().startswith("UUID=f935292d / ext4 ro 0 1\n")
    assert (box.root / "etc/mediabox/keep-dirs").read_text() == "/etc/vstack\n/var/lib/vdisplay\n/var/lib/dlisten\n"
    assert not [ln for ln in box.log() if "start" in ln], box.log()
    assert "systemctl mask --no-reload apt-daily.timer" in box.log()
    (box.state / "log").write_text("")
    r = box.run("apply")
    assert r.returncode == 0 and "changed=none" in r.stdout and box.log() == []


def test_the_units_that_write_to_the_root_at_every_boot_are_masked(tmp_path):
    """besiedka's first read-only boot, 22.12.2026 (Ubuntu 26.04): both failed, the box stayed `degraded`."""
    box = Box(tmp_path)
    assert box.run("apply").returncode == 0
    for unit in ("grub2-common.service", "systemd-networkd-persistent-storage.service"):
        assert f"systemctl mask --no-reload {unit}" in box.log()


def test_apply_on_a_read_only_box_closes_its_window(tmp_path):
    box = Box(tmp_path)
    subprocess.run([str(box.stub / "mount"), "-o", "remount,ro", "/"], env=box.env(), check=True)
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (box.state / "root-options").read_text().startswith("ro")
    assert box.log()[1:].count("mount -o remount,rw /") == 1


def test_a_camera_box_is_refused_untouched(tmp_path):
    box = Box(tmp_path)
    (box.root / "etc/systemd/system/vcapture.service").write_text("")
    r = box.run("apply")
    assert r.returncode == 1 and "is a camera box" in r.stderr
    assert (box.root / "etc/fstab").read_text() == FSTAB and box.log() == []


def test_what_a_service_wrote_is_still_there_after_the_next_boot(tmp_path):
    box = Box(tmp_path)
    assert box.run("apply").returncode == 0
    r = box.keep()
    assert r.returncode == 0, r.stderr
    store = box.root / "var/log/journal/.service-state"
    copy = store / "etc-vstack"
    assert (copy / "vdisplay.json").read_text() == "picked\n", "the first copy is the box's own"
    binds = (box.state / "mounts").read_text().splitlines()
    assert binds == [f"{copy} {box.root}/etc/vstack", f"{store}/var-lib-vdisplay {box.root}/var/lib/vdisplay",
                     f"{store}/var-lib-dlisten {box.root}/var/lib/dlisten"]
    (copy / "vdisplay.json").write_text("changed by the operator\n")
    (store / "var-lib-dlisten.new").mkdir()
    (box.state / "mounts").write_text("")  # the next boot
    assert box.keep().returncode == 0
    assert (copy / "vdisplay.json").read_text() == "changed by the operator\n"


def test_without_the_partition_the_services_still_get_a_place(tmp_path):
    box = Box(tmp_path, journal="tmpfs")
    assert box.run("apply").returncode == 0
    r = box.keep()
    assert r.returncode == 0 and "forgotten at the next boot" in r.stderr
    assert (box.root / "run/mediabox-keep/etc-vstack/vdisplay.json").read_text() == "picked\n"


def test_verify_names_what_is_missing_and_passes_after_the_boot(tmp_path):
    box = Box(tmp_path)
    r = box.run("verify")
    assert r.returncode == 1 and "the root is writable" in r.stderr and "fstab" in r.stderr
    assert (box.root / "etc/fstab").read_text() == FSTAB and box.log() == [], "verify writes nothing"
    assert box.run("apply").returncode == 0
    (box.state / "root-options").write_text("ro,relatime\n")
    (box.state / "mounts").write_text("s /etc/vstack\ns /var/lib/vdisplay\ns /var/lib/dlisten\n")
    r = box.run("verify")
    assert r.returncode == 0 and "RESULT-BOX: verify ok" in r.stdout, r.stdout + r.stderr


def test_a_service_nobody_read_yet_is_refused():
    r = bash('. "$1"; mediabox_keep_dirs "dsync newthing"', LIB)
    assert r.returncode == 1 and "what does 'newthing' write" in r.stderr


@pytest.mark.parametrize("box,why", [("cam5", "is a camera box"), ("strih-snv", "is a work PC")])
def test_the_cli_takes_only_a_plain_media_box(box, why):
    r = subprocess.run([str(CLI), "--plan", "--box", box], capture_output=True, text=True, env=dict(os.environ))
    assert r.returncode == 2 and why in r.stderr
    r = subprocess.run([str(CLI), "--plan", "--box", "mediabox-besiedka-snv"], capture_output=True, text=True)
    assert r.returncode == 0 and "_mr_mode=apply" in r.stdout


def test_a_box_whose_tmp_is_on_the_disk_is_refused(tmp_path):
    box = Box(tmp_path)
    (box.state / "tmp-type").write_text("")
    r = box.run("apply")
    assert r.returncode == 1 and "/tmp" in r.stderr
    assert (box.root / "etc/fstab").read_text() == FSTAB and box.log() == []


def test_a_damaged_partition_mounted_read_only_still_gives_the_services_a_place(tmp_path):
    box = Box(tmp_path)
    assert box.run("apply").returncode == 0
    (box.root / "var/log/journal").chmod(0o555)
    try:
        r = box.keep()
    finally:
        (box.root / "var/log/journal").chmod(0o755)
    assert r.returncode == 0 and "forgotten at the next boot" in r.stderr, r.stderr
    assert (box.root / "run/mediabox-keep/etc-vstack/vdisplay.json").read_text() == "picked\n"


def test_one_directory_that_cannot_be_bound_does_not_take_the_others_down(tmp_path):
    box = Box(tmp_path)
    assert box.run("apply").returncode == 0
    (box.root / "var/lib/vdisplay").rmdir()
    r = box.keep()
    assert r.returncode == 1 and "/var/lib/vdisplay" in r.stderr
    assert "/var/lib/dlisten" in (box.state / "mounts").read_text()
