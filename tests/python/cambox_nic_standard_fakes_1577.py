"""A fake live cambox for the issue-1577 live NIC-standard apply (not collected: no test_ prefix).

The issue-1407 fake read-only box (`ro_window_fakes_1407.make_box`: one root state shared by mount, findmnt,
sync, fuser, ...) plus what dstack's NIC standard needs on it:
- a fake sysfs (`nic_standard_fakes_1577.make_sysfs`) and the STATEFUL fake ethtool, so dstack's REAL pinned
  setter and checker read and set NICs that remember their values;
- a `python3` shim that runs dstack's pinned file (`python3 -I <file>.py ARGS`) as a module with its sysfs
  root and usbcore quirks path pointed into the test dir (the two are main() arguments, no CLI flag);
  `FAKE_LINK_DOWN=<port>` turns that port's operstate down after a real apply (a link that never came back);
- `apt-get` that refuses on a read-only root and otherwise "installs" ethtool (FAKE_APT_RC fails it, and it
  records what it read on stdin: the live program must never let apt read the rest of itself);
- `mv` and `rm` wrappers that refuse a path under the box's installed tree (FAKE_FS) while the root reads
  `ro`, so a write outside the rw window fails the way it does on a camera, and log `mv|rm <path> root=<mode>`;
- `udevadm` and `hostname` stubs.

`LiveBox(tmp)` builds it all; `.env()` carries every NIC_STANDARD_* path seam into the box tree and
`.run(text)` runs emitted remote text there with the stub-only PATH.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nic_standard_fakes_1577 as F  # noqa: E402
import ro_window_fakes_1407 as R  # noqa: E402

REPO = F.REPO
LIVE_LIB = REPO / "scripts" / "lib" / "cambox-nic-standard-live.sh"
CLI = REPO / "scripts" / "cambox-nic-standard-apply.sh"

_PY_SHIM = r'''
import importlib.util, os, sys
args = sys.argv[1:]
if args and args[0] == "-I":
    args = args[1:]
path, rest = args[0], args[1:]
net = os.path.join(os.environ["NIC_STANDARD_SYS"], "class", "net")
quirks = os.path.join(os.environ["FAKE_STATE"], "usbcore-quirks")
spec = importlib.util.spec_from_file_location("dstack_pinned", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
rc = m.main(rest, sysfs=net, quirks_path=quirks)
down = os.environ.get("FAKE_LINK_DOWN")
if down and path.endswith("nic-standard-apply.py") and "--dry-run" not in rest:
    open(os.path.join(net, down, "operstate"), "w").write("down\n")
sys.exit(rc or 0)
'''

_APT_GET = r'''
import os, shutil, sys
st = os.environ["FAKE_STATE"]
root = open(os.path.join(st, "root")).read().strip()
seen = sys.stdin.read() if not sys.stdin.isatty() else ""
with open(os.path.join(st, "log"), "a") as f:
    f.write("apt-get " + " ".join(sys.argv[1:]) + f" root={root} stdin={len(seen)}\n")
if root != "rw" and "install" in sys.argv:
    sys.stderr.write("E: Could not open lock file /var/lib/dpkg/lock-frontend - open (30: Read-only file system)\n")
    sys.exit(100)
if os.environ.get("FAKE_APT_SIGNAL") and "install" in sys.argv:
    # a signal to the program's own bash (found by its cmdline, never by guessing a parent) inside the window
    import signal
    pid = os.getppid()
    while pid > 1:
        if open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")[:2] == [b"/bin/bash", b"-s"]:
            os.kill(pid, getattr(signal, "SIG" + os.environ["FAKE_APT_SIGNAL"]))
            break
        pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
if os.environ.get("FAKE_APT_RC"):
    sys.stderr.write("E: Unable to locate package ethtool\n")
    sys.exit(int(os.environ["FAKE_APT_RC"]))
if "install" in sys.argv:
    stub = os.path.dirname(os.path.abspath(sys.argv[0]))
    shutil.copy(os.path.join(st, "ethtool.pending"), os.path.join(stub, "ethtool"))
    os.chmod(os.path.join(stub, "ethtool"), 0o755)
'''

_GUARD = '''#!/bin/bash
root="$(/bin/cat "$FAKE_STATE/root")"
for a in "$@"; do
  case "$a" in "$FAKE_FS"/*)
    if [ "$root" != rw ]; then echo "{tool}: cannot write '$a': Read-only file system" >&2; exit 1; fi
    echo "{tool} ${{a#"$FAKE_FS"}} root=$root" >> "$FAKE_STATE/log" ;;
  esac
done
exec {real} "$@"
'''

EXTRA_TOOLS = ("mkdir", "stat", "chown", "cut", "cmp", "paste", "timeout", "id", "tar", "gzip", "ls", "rmdir", "tee")

# One onboard port up (no Dante leg: --no-dante), one onboard port not cabled, the USB camera link.
NICS = {"enp1s0": "wired", "enp2s0": "wired-down", "enx001122": "wired"}
ETHTOOL = {
    "enp1s0": {"eee": "enabled - inactive", "pause": ["on", "on"]},
    "enp2s0": {"eee": "enabled - inactive", "pause": ["on", "on"]},
    "enx001122": {"eee": "enabled - inactive", "pause": ["on", "on"]},
}


def make_stage(dest):
    """What the CLI copies to the camera: scripts/lib + the pin, and dstack's three pinned files in
    dstack-release/<tag>/ (the fixture bytes)."""
    dest = Path(dest)
    shutil.copytree(REPO / "scripts" / "lib", dest / "scripts" / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(F.PIN, dest / "scripts" / "dstack-nic-standard.pin")
    tag = F.pin_value("DSTACK_NIC_STANDARD_TAG")
    d = dest / "dstack-release" / tag
    d.mkdir(parents=True)
    for name in ("nic-standard.json", "nic-standard-check.py", "nic-standard-apply.py"):
        shutil.copy(F.FIXTURES / name, d / name)
    return dest


class LiveBox:
    def __init__(self, tmp, root="ro", ethtool=True, nics=None, eth=None):
        self.tmp = Path(tmp)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.box = R.make_box(self.tmp, root=root)
        self.stub, self.state = self.box["stub"], self.box["state"]
        self.fs = self.tmp / "fs"
        self.fs.mkdir()
        self.sysfs = F.make_sysfs(self.tmp / "sys", dict(nics or NICS))
        (self.tmp / "eth").mkdir()
        bindir, self.eth_state, self.eth_log = F.make_ethtool(self.tmp / "eth", dict(eth or ETHTOOL))
        wrapper = (f'#!/bin/bash\nexec "{sys.executable}" "{self.tmp / "eth" / "fake_ethtool.py"}" '
                   f'"{self.eth_state}" "{self.eth_log}" "$@"\n')
        (self.state / "ethtool.pending").write_text(wrapper)
        if ethtool:
            self._put("ethtool", wrapper)
        self._put("python3", f"#!{sys.executable}\n{_PY_SHIM}")
        self._put("apt-get", f"#!{sys.executable}\n{_APT_GET}")
        self._put("udevadm", '#!/bin/bash\necho "udevadm $* root=$(/bin/cat "$FAKE_STATE/root")" >> "$FAKE_STATE/log"\n')
        self._put("hostname", "#!/bin/bash\necho cam7\n")
        # pgrep: "a setter fired by the routable hook still runs" for FAKE_SETTER_BUSY reads, then none
        # (never the host's own process table, where parallel test setters run).
        self._put("pgrep", '#!/bin/bash\necho "pgrep $* root=$(/bin/cat "$FAKE_STATE/root")" >> "$FAKE_STATE/log"\n'
                  'n=$(/bin/cat "$FAKE_STATE/pgrep-n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_STATE/pgrep-n"\n'
                  '[ "$n" -lt "${FAKE_SETTER_BUSY:-0}" ] && exit 0\nexit 1\n')
        for tool in EXTRA_TOOLS:
            real = shutil.which(tool, path="/usr/bin:/bin")
            assert real, f"{tool} not found on this host"
            (self.stub / tool).symlink_to(real)
        for tool in ("mv", "rm"):
            real = os.path.realpath(self.stub / tool)
            (self.stub / tool).unlink()
            self._put(tool, _GUARD.format(tool=tool, real=real))

    def _put(self, name, body):
        p = self.stub / name
        p.write_text(body)
        p.chmod(0o755)

    def env(self, **more):
        owner = (subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip() + ":"
                 + subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip())
        e = {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "HOME": str(self.state), "FAKE_FS": str(self.fs),
             "NIC_STANDARD_DIR": str(self.fs / "usr/local/lib/camera-box/nic-standard"),
             "NIC_STANDARD_APPLIER": str(self.fs / "usr/local/sbin/nic-standard-apply"),
             "NIC_STANDARD_UDEV_RULE": str(self.fs / "etc/udev/rules.d/70-nic-standard.rules"),
             "NIC_STANDARD_LEGACY_UDEV_RULE": str(self.fs / "etc/udev/rules.d/70-obs-box-eee-off.rules"),
             "NIC_STANDARD_DISPATCHER_HOOK": str(self.fs / "etc/networkd-dispatcher/routable.d/optimize-nic"),
             "NIC_STANDARD_OWNER": owner, "NIC_STANDARD_SYS": str(self.sysfs.parent.parent),
             "CAMBOX_NIC_STANDARD_LINK_WAIT_S": "2", "CAMBOX_NIC_STANDARD_LOG_DIR": str(self.state)}
        e.update({k: v for k, v in more.items() if v is not None})
        return e

    def run(self, text, **more):
        return subprocess.run(["/bin/bash", "-s"], input=text, env=self.env(**more),
                              capture_output=True, text=True, timeout=120)

    def log(self):
        return R.log(self.box)

    def root(self):
        return R.root(self.box)

    def nics(self):
        return F.state_of(self.eth_state)

    def eth_calls(self):
        return [ln for ln in self.eth_log.read_text().splitlines() if ln]

    def sets(self):
        return [c for c in self.eth_calls() if c.startswith(("--set-eee", "-A "))]

    def hook(self):
        return self.fs / "etc/networkd-dispatcher/routable.d/optimize-nic"

    def installed(self):
        """Every file under the box's installed tree, relative."""
        return sorted(str(p.relative_to(self.fs)) for p in self.fs.rglob("*") if p.is_file())


def program(mode, stage):
    """The remote program for MODE on the stage, built by the real lib on dev1's side."""
    r = subprocess.run(["/bin/bash", "-c", 'set -euo pipefail\n. "$1"\ncambox_nic_standard_program "$2" "$3"',
                        "harness", str(LIVE_LIB), mode, str(stage)],
                       env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout
