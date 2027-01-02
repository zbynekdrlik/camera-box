"""A fake cambox for the issue-1566 tests (not collected: no test_ prefix).

It extends the issue-1407 read-only-root box with one stateful machine: camera-box and the intercom
service with their systemd states, the processes and THREADS in /proc (the PCM owner is always a thread
whose id is not the main PID and whose name is not the program's), the ALSA status files, UDP 6980, the
drop-in files as systemd merges them, and time (each `sleep` is one tick). A program that takes the card
or the port while another process has it is logged as `CONFLICT`: no test may ever see that line. The
file tools refuse to write under the fake filesystem while its root is read-only.

`knobs` (a set of words) injects the faults; each is read below. Nothing touches the host.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

from ro_window_fakes_1407 import make_box

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "cambox-intercom.sh"
SWITCH = REPO / "scripts" / "lib" / "cambox-intercom-switch.sh"

# The released v1.9.43 / v1.9.44 argv: `--config <file>` to run, `--check-config --config <file>` to check.
UNIT_TEXT = ("[Service]\nExecStart=/usr/local/bin/intercom-cambox --config /etc/intercom-cambox/config.toml\n"
             "Nice=10\nLimitRTPRIO=0\n")
BIN_TEXT = ('#!/bin/sh\n[ "$1" = --check-config ] && [ "$2" = --config ] || exit 2\n'
            'if grep -q bad "$3"; then echo "config says bad"; exit 1; fi\nexit 0\n')

_SIM = r'''
import json, os, shutil, sys
ST = os.environ["FAKE_STATE"]
FS = os.path.join(ST, "fs")
CAM, SVC = "vcapture.service", "intercom-cambox.service"
ETC = FS + "/etc/systemd/system/"
KNOBS = set(os.environ.get("FAKE_KNOBS", "").split())
m = json.load(open(ST + "/machine.json"))


def rootmode():
    return open(ST + "/root").read().strip()


def log(line):
    with open(ST + "/log", "a") as f:
        f.write(line + " root=" + rootmode() + "\n")


def spawn(name, env):
    m["next"] += 10
    pid = m["next"]
    m["procs"][str(pid)] = {"name": name, "env": env, "start": 1000 + pid}
    return pid


def kill(pid):
    m["procs"].pop(str(pid), None)
    for k in ("c", "p", "port"):
        if m[k] == pid:
            m[k] = 0


def take(pid, what=("c", "p", "port")):
    for k in what:
        if m[k] and m[k] != pid:
            log(f"CONFLICT {k}: {pid} wants it, {m[k]} has it")
            return
    for k in what:
        m[k] = pid


def merged_env():
    files = {}
    for d in (FS + "/run/systemd/system/vcapture.service.d", ETC + "vcapture.service.d"):
        if os.path.isdir(d):
            for n in os.listdir(d):
                if n.endswith(".conf"):
                    files[n] = os.path.join(d, n)
    env = {"NDI_RUNTIME_DIR_V6": "/usr/lib/ndi"}
    for n in sorted(files):
        for line in open(files[n]):
            if line.startswith("Environment="):
                k, v = line.strip()[12:].split("=", 1)
                env[k] = v
    return env


def camera_up():
    m["cam"].update(active="active", sub="running", pid=spawn("vcapture", dict(m["loaded"])))
    if "cam-no-env" in KNOBS:
        m["procs"][str(m["cam"]["pid"])]["env"] = {}
    if m["loaded"].get("CAMERA_BOX_INTERCOM") != "off" and "cam-no-intercom" not in KNOBS:
        take(m["cam"]["pid"])


def service_up():
    s = m["svc"]
    cond = ETC + "vcapture.service.d/zz-rig-direct-intercom-off.conf"
    if os.path.exists(ETC + "intercom-cambox.service.d/camera-box-rig-direct.conf") and os.path.exists(cond):
        log("condition-failed " + SVC)
        return
    s.update(active="active", sub="running", pid=spawn("intercom-cambox", {"A": "1"}), age=0)
    if "svc-off" in KNOBS:  # switched off by its own on/off: it runs, and holds nothing
        return
    take(s["pid"], ("p", "port") if "svc-one-way" in KNOBS else ("c", "p", "port"))


def render():
    """/proc and /proc/asound from the machine."""
    p = FS + "/proc"
    for d in os.listdir(p):
        if d.isdigit():
            shutil.rmtree(f"{p}/{d}")
    os.makedirs(p + "/1")
    open(p + "/1/status", "w").write("Name:\tsystemd\nCpus_allowed_list:\t0-1\n")
    for pid, q in m["procs"].items():
        for task, name in ((int(pid), q["name"]), (int(pid) + 3, "audio-thread")):
            d = f"{p}/{task}"
            os.makedirs(d)
            if not (task != int(pid) and "owner-exits" in KNOBS):
                open(d + "/status", "w").write(f"Name:\t{name}\nTgid:\t{pid}\nPid:\t{task}\nCpus_allowed_list:\t0-1\n")
            sched = ["50", "1"] if q["name"] == "intercom-cambox" and "svc-rt" in KNOBS else ["0", "0"]
            rest = " ".join(["S"] + ["1"] * 18 + [str(q["start"])] + ["0"] * 17 + sched)  # 40 rt_priority, 41 policy
            open(d + "/stat", "w").write(f"{task} (a ) odd name) {rest}\n")
            open(d + "/comm", "w").write(name + "\n")
            open(d + "/environ", "w").write("".join(f"{k}={v}\0" for k, v in q["env"].items()))
        write_tasks(p, int(pid), q)
    for k in ("c", "p"):
        text = "closed\n"
        if m[k]:
            text = f"state: RUNNING\nowner_pid   : {m[k] + 3}\ntrigger_time: 12.5\n"
        if f"status-odd-{k}" in KNOBS:
            text = "???\n"
        if f"status-noowner-{k}" in KNOBS:
            text = "state: OPEN\n"
        f = f"{p}/asound/card1/pcm0{k}/sub0/status"
        if f"status-gone-{k}" in KNOBS:
            if os.path.exists(f):
                os.remove(f)
        else:
            open(f, "w").write(text)


def write_tasks(p, pid, q):
    """/proc/<pid>/task/<tid>/{stat,comm,status}: every thread of the process with its own scheduling and
    cpus (issue 1566: the intercom-cambox `audio` thread may ask SCHED_FIFO <= 10). Knobs shape the
    service's threads: svc-audio-fifo10 / -fifo11 / -rr10, svc-worker-fifo5 (a FIFO thread with another
    name), svc-two-audio (a second FIFO `audio` thread), svc-audio-cpu3 (the audio thread off PID 1's cpus)."""
    svc = q["name"] == "intercom-cambox"
    main = ["50", "1"] if svc and "svc-rt" in KNOBS else ["0", "0"]
    tname, tsched, tcpus = ("audio" if svc else "audio-thread"), ["0", "0"], "0-1"
    extra = []
    if svc:
        if "svc-audio-fifo10" in KNOBS or "svc-two-audio" in KNOBS or "svc-audio-cpu3" in KNOBS:
            tsched = ["10", "1"]
        if "svc-audio-fifo11" in KNOBS:
            tsched = ["11", "1"]
        if "svc-audio-rr10" in KNOBS:
            tsched = ["10", "2"]
        if "svc-worker-fifo5" in KNOBS:
            tname, tsched = "worker", ["5", "1"]
        if "svc-audio-cpu3" in KNOBS:
            tcpus = "3"
        if "svc-two-audio" in KNOBS:
            extra = [(pid + 5, "audio", ["10", "1"], "0-1")]
    for tid, name, sched, cpus in [(pid, q["name"], main, "0-1"), (pid + 3, tname, tsched, tcpus)] + extra:
        d = f"{p}/{pid}/task/{tid}"
        os.makedirs(d)
        rest = " ".join(["S"] + ["1"] * 18 + [str(q["start"])] + ["0"] * 17 + sched)
        open(d + "/stat", "w").write(f"{tid} (a ) odd name) {rest}\n")
        open(d + "/comm", "w").write(name + "\n")
        open(d + "/status", "w").write(f"Name:\t{name}\nTgid:\t{pid}\nPid:\t{tid}\nCpus_allowed_list:\t{cpus}\n")


def save():
    render()
    json.dump(m, open(ST + "/machine.json", "w"))
'''

_SYSTEMCTL = r'''
args = sys.argv[1:]
verb = args[0] if args else ""
units = [a for a in args[1:] if not a.startswith("-") and a.endswith(".service")]
if "vcapture" in args:
    units.append(CAM)
unit = units[-1] if units else ""
if verb == "show" and "Nice" in args:
    print("Nice=10\nCPUSchedulingPolicy=0\nLimitRTPRIO=0\nDynamicUser=yes\nAmbientCapabilities=")
    sys.exit(0)
if verb == "show":
    if "--value" in args and "Environment" in args:
        if "loaded-unread" in KNOBS:
            sys.exit(1)
        print(" ".join(f"{k}={v}" for k, v in m["loaded"].items()))
        sys.exit(0)
    if (unit == SVC and "svc-unread" in KNOBS) or (unit == CAM and "cam-unread" in KNOBS):
        sys.exit(1)
    u = m["cam"] if unit == CAM else m["svc"]
    load = "loaded" if unit == CAM or m["svc"]["loaded"] else "not-found"
    print(f"LoadState={load}\nActiveState={u['active']}\nSubState={u['sub']}")
    print("UnitFileState=" + ("" if load == "not-found" else "enabled" if u["enabled"] else "disabled"))
    if not (unit == SVC and "svc-no-mainpid" in KNOBS):
        print(f"MainPID={u['pid']}")
    sys.exit(0)
if verb == "is-enabled":
    if "enabled-unread" in KNOBS:
        print("bad"); sys.exit(1)
    if not os.path.exists(ETC + SVC):
        print("not-found"); sys.exit(4)
    print("enabled" if m["svc"]["enabled"] else "disabled")
    sys.exit(0 if m["svc"]["enabled"] else 1)
log("systemctl " + " ".join(args))
rc = 0
if verb in ("start", "restart", "enable", "disable") and rootmode() == "rw" and verb in ("start", "restart"):
    open(ST + "/writer", "w").write("x")
if verb in ("enable", "disable"):
    if rootmode() != "rw" or f"{verb}-fails" in KNOBS:
        sys.stderr.write(f"Failed to {verb} unit\n"); rc = 1
    else:
        m["svc"]["enabled"] = verb == "enable"
        if "--no-reload" not in args:
            log("RELOADED-IN-WINDOW")
elif verb == "daemon-reload":
    m["reloads"] = m.get("reloads", 0) + 1
    if "reload-fails" in KNOBS or ("reload-fails-once" in KNOBS and m["reloads"] == 1):
        rc = 1
    else:
        m["loaded"] = merged_env()
        m["svc"]["loaded"] = os.path.exists(ETC + SVC)
elif verb == "reset-failed":
    m["svc"]["active"], m["svc"]["sub"] = "inactive", "dead"
elif verb == "restart" and unit == CAM:
    old = m["cam"]["pid"]
    m["restarts"] = m.get("restarts", 0) + 1
    if "cam-dies" in KNOBS or ("cam-dies-once" in KNOBS and m["restarts"] == 1):
        kill(old)
        m["cam"].update(active="failed", sub="failed", pid=0)
        rc = 1
    else:
        if "cam-old-stays" not in KNOBS:
            kill(old)
        camera_up()
elif verb == "start" and unit == SVC:
    if "svc-start-fails" in KNOBS:
        m["svc"].update(active="failed", sub="failed", pid=0); rc = 1
    else:
        service_up()
elif verb == "stop" and unit == SVC:
    s = m["svc"]
    if "stop-stuck" in KNOBS:       # SIGKILL did not help: systemd gave up, the process is still there
        s.update(active="failed", sub="failed", pid=0); rc = 1
    elif "stop-retries" in KNOBS:   # the unit is still retrying; it holds nothing at this moment
        kill(s["pid"])
        s.update(active="activating", sub="auto-restart", pid=0)
    elif "stop-slow" in KNOBS:      # the unit reads stopped, its process needs three more ticks
        m["dying"] = [s["pid"], 3]
        s.update(active="inactive", sub="dead", pid=0)
    else:
        kill(s["pid"])
        s.update(active="inactive", sub="dead", pid=0)
save()
sys.exit(rc)
'''

_SLEEP = r'''
s = m["svc"]
if m.get("dying"):
    m["dying"][1] -= 1
    if m["dying"][1] <= 0:
        kill(m["dying"][0])
        m["dying"] = None
if "svc-exits" in KNOBS:
    if s["active"] == "active":
        s["age"] = s.get("age", 0) + 1
        if s["age"] >= 2:
            kill(s["pid"])
            s.update(active="activating", sub="auto-restart", pid=0)
    elif s["active"] == "activating":
        service_up()
m["ticks"] = m.get("ticks", 0) + 1
if os.environ.get("FAKE_HUP_AT") == str(m["ticks"]):
    import signal
    os.kill(os.getppid(), signal.SIGHUP)
save()
'''

_SS = r'''
if "ss-fails" in KNOBS:
    sys.exit(1)
if "ss-noheader" not in KNOBS:
    print("State  Recv-Q Send-Q Local Address:Port Peer Address:PortProcess")
proc = lambda pid: "" if "ss-noproc" in KNOBS else f'users:(("{m["procs"].get(str(pid), {}).get("name", "x")}",pid={pid},fd=9))'
if "-uanp" in sys.argv and m["port"]:
    print(f"UNCONN 0      0      0.0.0.0:6980      0.0.0.0:*    {proc(m['port'])}")
if "-tlnp" in sys.argv and m.get("tcp"):
    print(f"LISTEN 0      128    0.0.0.0:{sys.argv[-1].split(':')[-1]}      0.0.0.0:*    {proc(m['tcp'])}")
'''

# A file tool that refuses to write under the fake fs on a read-only root. FAKE_TOOL_FAIL = `tool text`
# makes that tool fail when an argument contains the text (only on its first use with FAKE_TOOL_ONCE=1).
_GUARD = r'''
import os, sys
st = os.environ["FAKE_STATE"]
fs = os.path.join(st, "fs")
tool = os.path.basename(sys.argv[0])
mode = open(os.path.join(st, "root")).read().strip()
args = sys.argv[1:]
touch = [a for a in args if a.startswith(fs) and not a.startswith(fs + "/run/")]  # /run is a tmpfs
if tool == "cp":
    touch = [a for a in touch if a == args[-1]]
with open(os.path.join(st, "log"), "a") as f:
    f.write(f"{tool} {' '.join(args)} root={mode}\n")
if touch and mode != "rw":
    sys.stderr.write(f"{tool}: Read-only file system: {touch[0]}\n")
    sys.exit(1)
for knob in ("FAKE_TOOL_FAIL", "FAKE_TOOL_FAIL2"):  # FAKE_TOOL_FAIL2 always fails (no ONCE)
    want = os.environ.get(knob, "").split(" ", 1)
    mark = os.path.join(st, "tool-failed")
    if len(want) == 2 and want[0] == tool and any(want[1] in a for a in args):
        if knob == "FAKE_TOOL_FAIL2" or os.environ.get("FAKE_TOOL_ONCE") != "1" or not os.path.exists(mark):
            open(mark, "w").close()
            sys.stderr.write(f"{tool}: Input/output error\n")
            sys.exit(1)
os.execv("/bin/" + tool, [tool] + args)
'''


class Box:
    """One fake camera. `mode` = what it is now (files, systemd and processes agree)."""

    def __init__(self, tmp_path, mode="in-program", name="CAM7", rig=False):
        self.dir = tmp_path
        box = make_box(tmp_path)
        self.stub, self.state = box["stub"], box["state"]
        self.fs = self.state / "fs"
        for d in ("etc/systemd/system/vcapture.service.d", "etc/systemd/system/intercom-cambox.service.d",
                  "run/systemd/system/vcapture.service.d", "usr/local/bin", "proc/asound/card0/pcm3p/sub0",
                  "proc/asound/card1/pcm0c/sub0", "proc/asound/card1/pcm0p/sub0", "proc/asound/card1/pcm0p/sub1"):
            (self.fs / d).mkdir(parents=True)
        self.put("proc/uptime", "1 1\n")
        self.put("proc/asound/card0/id", "PCH\n")
        self.put("proc/asound/card0/pcm3p/sub0/status", "state: RUNNING\nowner_pid   : 999999\n")
        self.put("proc/asound/card1/id", "HID\n")
        self.put("proc/asound/card1/pcm0p/sub1/status", "closed\n")
        self.put("etc/systemd/system/vcapture.service.d/genlock.conf", "[Service]\nEnvironment=CAMERA_BOX_GENLOCK_FPS=60\n")
        self.put("run/systemd/system/vcapture.service.d/zz-intercom-target.conf",
                 "[Service]\nEnvironment=CAMERA_BOX_INTERCOM_TARGET=hub.example\n")
        for tool, body in (("systemctl", _SIM + _SYSTEMCTL), ("sleep", _SIM + _SLEEP), ("ss", _SIM + _SS)):
            self.tool(tool, body)
        for tool in ("cp", "mv", "rm", "mkdir", "chmod", "rmdir", "ln"):
            self.tool(tool, _GUARD)
        self.tool("hostname", f"print({name!r})")
        (self.stub / "timeout").symlink_to(shutil.which("timeout", path="/usr/bin:/bin"))
        self.stage = tmp_path / "stage"
        self.stage.mkdir()
        (self.stage / "intercom-cambox").write_text(BIN_TEXT)
        (self.stage / "intercom-cambox").chmod(0o755)
        (self.stage / "intercom-cambox.service").write_text(UNIT_TEXT)
        (self.stage / "config.toml").write_text("ok = true\n")
        self.machine({"next": 4000, "procs": {}, "c": 0, "p": 0, "port": 0, "loaded": {}, "tcp": 0,
                      "cam": {"active": "inactive", "sub": "dead", "pid": 0, "enabled": True},
                      "svc": {"active": "inactive", "sub": "dead", "pid": 0, "enabled": False, "loaded": False}})
        if mode != "in-program":
            self.put("etc/systemd/system/vcapture.service.d/intercom-mode.conf", self.lib("cambox_intercom_dropin_content service") + "\n")
        if mode == "service":
            self.put("etc/systemd/system/intercom-cambox.service", "[Service]\nExecStart=/usr/local/bin/intercom-cambox old\n")
            self.put("etc/systemd/system/intercom-cambox.service.d/camera-box-rig-direct.conf",
                     self.lib("cambox_intercom_condition_content") + "\n")
            self.put("usr/local/bin/intercom-cambox", "old program\n")
            self.put("etc/intercom-cambox/config.toml", "old config\n")
        if rig:
            self.put("etc/systemd/system/vcapture.service.d/zz-rig-direct-intercom-off.conf",
                     "[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n")
        m = self.machine()
        m["svc"]["enabled"] = mode == "service"
        self.machine(m)
        self.sim("m['loaded'] = merged_env(); m['svc']['loaded'] = os.path.exists(ETC + SVC); camera_up()")
        if mode == "service" and not rig:
            self.sim("service_up()")
        (self.state / "log").write_text("")

    def put(self, rel, text):
        p = self.fs / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def tool(self, name, body):
        p = self.stub / name
        if p.exists() or p.is_symlink():
            p.unlink()
        p.write_text(f"#!{sys.executable} -IS\n{body}")  # -IS: a fast start
        p.chmod(0o755)

    def env(self, knobs=(), **fake):
        return {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "HOME": str(self.state),
                "FAKE_KNOBS": " ".join(knobs), **fake}

    def sim(self, code, knobs=()):
        """Run `code` on the machine (and write it back, with /proc)."""
        subprocess.run([sys.executable, "-IS", "-c", _SIM + "\n" + code + "\nsave()"], env=self.env(knobs), check=True)

    def machine(self, new=None):
        p = self.state / "machine.json"
        if new is not None:
            p.write_text(json.dumps(new))
        return json.loads(p.read_text())

    def lib(self, body, *args, check=True):
        """Run dev1-side library code; its on-box paths point at this fake filesystem."""
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.state), "CAMBOX_INTERCOM_FS": str(self.fs)}
        r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{SWITCH}"\n_cic_tries=6 _cic_need=3\n{body}', "h", *args],
                           env=env, capture_output=True, text=True, timeout=60)
        assert "unbound variable" not in r.stderr and "command not found" not in r.stderr, r.stderr
        if check:
            assert r.returncode == 0, r.stderr
            return r.stdout
        return r

    def sha(self, name):
        return subprocess.run(["sha256sum", str(self.stage / name)], capture_output=True, text=True).stdout.split()[0]

    def program(self, mode, phase="live", camera="cam7", shas=None, port="8793"):
        args = [phase, camera, mode]
        if mode == "service":
            shas = shas or [self.sha(n) for n in ("intercom-cambox", "intercom-cambox.service", "config.toml")]
            args += [str(self.stage), *shas, port]
        return self.lib('_cambox_intercom_build "$@"', *args)

    def run(self, text, knobs=(), stdin=True, **fake):
        """Run a program the way a camera gets it: `bash -s` with the text on stdin."""
        self.sim("pass", knobs)
        (self.state / "log").write_text("")
        if stdin:
            return subprocess.run(["/bin/bash", "-s"], input=text, env=self.env(knobs, **fake),
                                  capture_output=True, text=True, timeout=110)
        return subprocess.run(["/bin/bash", "-c", text], env=self.env(knobs, **fake),
                              capture_output=True, text=True, timeout=110)

    def switch(self, mode, knobs=(), **fake):
        return self.run(self.program(mode), knobs, **fake)

    def log(self):
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln.strip()]

    def calls(self, prefix="systemctl"):
        return [ln for ln in self.log() if ln.startswith(prefix)]

    def root(self):
        return (self.state / "root").read_text().strip()

    def files(self):
        """Every provisioned file -> its text (the saved copy, /proc and /run are not part of it; nor is
        the state unit of issue 1602: cambox-tally uses it too, so a rollback leaves it)."""
        out = {}
        for top in ("etc", "usr/local/bin"):
            for p in sorted((self.fs / top).rglob("*")):
                if p.is_file() and p.name != "cambox-state.service":
                    out[str(p.relative_to(self.fs))] = p.read_text()
        return out

    def owners(self):
        """(card capture, card playback, port) as `cam`, `svc`, `-` or the raw pid."""
        m = self.machine()
        names = {0: "-", m["cam"]["pid"] or -1: "cam", m["svc"]["pid"] or -2: "svc"}
        return tuple(names.get(m[k], str(m[k])) for k in ("c", "p", "port"))
