#!/usr/bin/env python3
"""try.py IMAGE OUT_DIR: starts the stick in a virtual computer with UEFI and a disk of its own, and checks what issue
1780 asks for: it opens the page by itself and full screen, keeps the browser's data, scales a 4K screen, leaves the
computer's disk as it was and hardly writes to itself. Needs qemu, ovmf, sshpass, mtools, and /dev/kvm to be quick."""
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time

IMAGE, OUT = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
STICK, DISK, VARS = OUT / "stick.img", OUT / "own-disk.img", OUT / "vars.fd"
PAGE = b"""<!doctype html><title>operator</title><body style="background:#264;color:#fff;font:40px sans-serif">
<p id=t>operator page</p><script>
const before = localStorage.getItem('kept'); localStorage.setItem('kept', 'yes');
setTimeout(() => fetch('/seen', {method: 'POST', body: JSON.stringify({before, w: innerWidth, h: innerHeight, dpr: devicePixelRatio,
  sw: screen.width, sh: screen.height, agent: navigator.userAgent})}), 3000);  // the window manager fills the screen first
</script>"""
seen = []


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, text=True, capture_output=True, **kw).stdout


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 22):
            h.update(block)
    return h.hexdigest()


def ssh(cmd, check=True):
    r = subprocess.run(["sshpass", "-p", "newlevel", "ssh", "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o",
                        "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=5",
                        "newlevel@127.0.0.1", cmd], text=True, capture_output=True, timeout=120)
    if check and r.returncode:  # the check that reads the answer fails then, and the later ones still run
        print(f"ssh {cmd!r} ended with {r.returncode}: {r.stdout}{r.stderr}", flush=True)
    return r.stdout.strip()


def wait(what, test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if value := test():
                return value
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)
    raise SystemExit(f"FAILED: {what}, not within {seconds} s")


class Computer:
    def __init__(self, name, width, height):
        self.name, self.mon = name, OUT / "mon.sock"
        self.mon.unlink(missing_ok=True)
        kvm = os.access("/dev/kvm", os.W_OK)
        self.slow = 1 if kvm else 8
        self.start = time.time()
        self.p = subprocess.Popen(
            ["qemu-system-x86_64", "-machine", "q35", *(["-enable-kvm", "-cpu", "host"] if kvm else ["-cpu", "max"]),
             "-m", "4096", "-smp", "4", "-display", "none", "-serial", f"file:{OUT / (name + '-serial.log')}",
             "-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd",
             "-drive", f"if=pflash,format=raw,file={VARS}",
             "-drive", f"id=own,if=none,format=raw,file={DISK}", "-device", "ide-hd,drive=own,bus=ide.0",
             "-device", "qemu-xhci", "-drive", f"id=stick,if=none,format=raw,file={STICK}",
             "-device", "usb-storage,drive=stick", "-device", "usb-kbd", "-device", "usb-tablet",
             "-vga", "none", "-device", f"VGA,vgamem_mb=64,xres={width},yres={height}",
             "-netdev", "user,id=n,hostfwd=tcp:127.0.0.1:2222-:22", "-device", "e1000e,netdev=n",
             "-monitor", f"unix:{self.mon},server,nowait"])

    def monitor(self, line):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(self.mon))
            time.sleep(0.3)
            s.sendall(line.encode() + b"\n")
            time.sleep(1)

    def picture(self):
        self.monitor(f"screendump {OUT / (self.name + '.ppm')}")

    def page(self):
        n = len(seen)
        try:
            wait(f"{self.name}: the page opened by itself", lambda: len(seen) > n, 180 * self.slow)
        finally:
            self.picture()
        print(f"{self.name}: page after {time.time() - self.start:.0f} s: {seen[-1]}", flush=True)
        wait(f"{self.name}: ssh answers", lambda: ssh("true", check=False) == "" and ssh("echo yes", check=False) == "yes", 120)
        return seen[-1]

    def off(self):
        self.monitor("system_powerdown")
        self.p.wait(timeout=120 * self.slow)

    def pull(self):
        self.p.kill()
        self.p.wait()


def main():
    shutil.copyfile(IMAGE, STICK)
    shutil.copyfile("/usr/share/OVMF/OVMF_VARS_4M.fd", VARS)
    settings = OUT / "settings.txt"
    settings.write_text("URL=http://10.0.2.2:8000/\nKEYBOARD=sk,us\nSCALE=auto\n")
    run("mcopy", "-o", "-i", f"{STICK}@@1M", settings, "::operator/settings.txt")
    grub = OUT / "grub.cfg"  # the journal on the serial port, for the log of a start that fails
    grub.write_text((pathlib.Path(__file__).parent / "grub.cfg").read_text().replace(
        "boot=stick", "boot=stick console=ttyS0 systemd.journald.forward_to_console=1"))
    run("mcopy", "-o", "-i", f"{STICK}@@1M", grub, "::EFI/ubuntu/grub.cfg")
    # The computer's own disk: a system partition and a swap, both of which an ordinary Linux would like to use.
    with open(DISK, "wb") as f:
        f.truncate(1 << 30)
    run("sgdisk", "-n", "1:1M:+600M", "-t", "1:8300", "-n", "2:0:0", "-t", "2:8200", DISK)
    part = OUT / "part.img"
    with open(part, "wb") as f:
        f.truncate(600 << 20)
    run("/usr/sbin/mkfs.ext4", "-q", part)
    run("dd", f"if={part}", f"of={DISK}", "bs=1M", "seek=1", "conv=notrunc")
    swap = OUT / "swap.img"
    with open(swap, "wb") as f:
        f.truncate(400 << 20)
    run("/usr/sbin/mkswap", swap)
    run("dd", f"if={swap}", f"of={DISK}", "bs=1M", "seek=601", "conv=notrunc")
    own = sha(DISK)
    threading.Thread(target=http.server.ThreadingHTTPServer(("0.0.0.0", 8000), Page).serve_forever, daemon=True).start()
    bad = []

    def check(what, ok, got=""):
        print(f"{'ok  ' if ok else 'FAIL'} {what}{f': {got}' if got else ''}", flush=True)
        if not ok:
            bad.append(what)

    a = Computer("first-start", 1920, 1080)
    try:
        v = a.page()
        check("the page fills the screen", (v["w"], v["h"]) == (v["sw"], v["sh"]), v)
        check("a small screen has scale 1", v["dpr"] == 1, v["dpr"])
        disks = ssh("lsblk -Pno NAME,TRAN,RO,MOUNTPOINTS")
        rows = [dict(x.split("=", 1) for x in line.replace('"', "").split(" ") if "=" in x) for line in disks.splitlines()]
        other = [r for r in rows if r["NAME"].startswith("sd") and next(
            q for q in rows if q["NAME"] == r["NAME"][:3])["TRAN"] != "usb"]
        check("the computer's own disk is there, read-only and not mounted",
              len(other) == 3 and all(r["RO"] == "1" and not r["MOUNTPOINTS"] for r in other), other)
        check("no swap is used", ssh("cat /proc/swaps | wc -l") == "1")
        check("no unit failed", ssh("systemctl --failed --no-legend --plain") == "", ssh("systemctl --failed --no-legend --plain"))
        # the stick's first partition and the system in it, and no other disk
        mounts = [m.split() for m in ssh("grep ^/dev/ /proc/mounts").splitlines()]
        check("only the stick is mounted, and read-only", {m[1] for m in mounts} == {"/run/stick", "/run/stick-ro"}
              and all(m[3].split(",")[0] == "ro" for m in mounts), mounts)
        stick = ssh("lsblk -dnro NAME,TRAN | awk '$2==\"usb\"{print $1}'")
        written = lambda: int(ssh(f"awk '{{print $7}}' /sys/block/{stick}/stat"))  # noqa: E731
        time.sleep(60)  # Chrome puts the page's data onto its disk a moment after it got them
        ssh("sudo systemctl start operator-keep.service")
        w0 = written()
        time.sleep(240)
        ssh("sudo systemctl start operator-keep.service")
        check("four quiet minutes write next to nothing to the stick", written() - w0 < 20480, f"{(written() - w0) // 2} KiB")
        kept = ssh("journalctl -u operator-keep.service -o cat --no-pager | grep ^kept")
        check("what is kept is small", kept and all(int(k.split()[1]) < 5 << 20 for k in kept.splitlines()), kept)
        ssh("sudo systemctl start operator-keep.service")
        print(ssh("free -m; df -h / | tail -1; systemd-analyze; google-chrome-stable --version; uname -r"), flush=True)
        key = ssh("sudo cat /etc/ssh/ssh_host_ed25519_key.pub")
        a.pull()  # as if somebody pulled the plug
    except BaseException:
        a.picture()
        print(ssh("journalctl -b --no-pager | tail -150", check=False), flush=True)
        a.pull()
        raise
    check("the computer's own disk is unchanged", sha(DISK) == own)

    b = Computer("second-start-4k", 3840, 2160)
    try:
        v = b.page()
        check("the browser kept its data over a pulled plug", v["before"] == "yes", v)
        check("a 4K screen has scale 2", v["dpr"] == 2 and v["w"] == 1920, v)
        check("the ssh key stayed the same", ssh("sudo cat /etc/ssh/ssh_host_ed25519_key.pub") == key)
        b.off()
    except BaseException:
        b.picture()
        print(ssh("journalctl -b --no-pager | tail -150", check=False), flush=True)
        b.pull()
        raise
    check("the computer's own disk is unchanged after the second start", sha(DISK) == own)
    for f in (STICK, DISK, part, swap, VARS):
        f.unlink()
    if bad:
        raise SystemExit("FAILED: " + "; ".join(bad))


main()
