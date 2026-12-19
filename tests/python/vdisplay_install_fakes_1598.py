"""A fake plain-Linux media box for the issue-1598 vdisplay installer (not collected: no test_ prefix).

`Box(tmp)` is the box: a root tree (`root/`: sysfs DRM connectors with a real EDID, /proc/asound with the
HDA card's PCM dirs, /dev/dri/card1, /usr/lib/ndi) and a stub-only PATH that RUNS the remote program:
- `findmnt` (the root's mount options), `uname`, `id`, `hostname`;
- STATEFUL `dpkg-query` + `apt-get` (installed packages), `systemctl` (enabled/active units, daemon-reload);
- `amixer cget iface=PCM,name=ELD,device=N` answering the issue-1424 ELD fixtures, `aplay -L`;
- `timeout` that answers the program's `/dev/tcp/<peer>/22` probe from FAKE_PEERS_UP (no network ever),
  and the box-side `sshpass` of the NDI recipe, which always fails (so the recipe never reaches its tail,
  which writes /etc/ld.so.conf.d on the host);
- a logging `curl` wrapper around the real curl, fetching the release from a file:// mirror;
- the real coreutils for everything else.
`Cli(tmp, box)` is dev1: a scratch tree whose scripts/ links every real file except the pin (the test pin
names the fake binary's sha256), a fake `sshpass` that runs what the CLI sends on the Box, and a fake `curl`
for the read-back that serves vdisplay status JSON from a sequence.
"""
import hashlib
import json
import re
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LIB = REPO / "scripts" / "lib" / "vdisplay-install.sh"
CLI = REPO / "scripts" / "vdisplay-install.sh"
READBACK = REPO / "scripts" / "vdisplay_readback.py"
PIN = REPO / "scripts" / "vdisplay-release.pin"
FIX = REPO / "tests" / "fixtures" / "vdisplay_pinned_1598"
FIX_1424 = REPO / "tests" / "fixtures" / "drm_output_audio_1424.tsv"
SOURCE = "STRIH-SNV (2ME PGM)"
STAGED = "/tmp/vdisplay-install.Ab12Cd"


def pin_values(path=PIN):
    out = {}
    for line in Path(path).read_text().splitlines():
        if line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k] = v
    return out


def fixture_1424(kind, name):
    for line in FIX_1424.read_text().splitlines():
        cols = line.split("\t")
        if len(cols) >= 3 and cols[0] == kind and cols[1] == name:
            return cols[2]
    raise KeyError((kind, name))


def run_lib(body, *args, env=None):
    """BODY under `set -euo pipefail` with the lib sourced; ARGS are $1.. (never inside the script text)."""
    e = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$0"\n' + body, str(LIB), *args],
                          capture_output=True, text=True, env=e, timeout=60)


_DPKG_QUERY = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]
pkg = sys.argv[-1]
inst = json.load(open(os.path.join(st, "dpkg.json")))
if pkg in inst:
    sys.stdout.write("install ok installed")
    sys.exit(0)
sys.stderr.write(f"dpkg-query: no packages found matching {pkg}\n")
sys.exit(1)
'''

_APT_GET = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]
with open(os.path.join(st, "log"), "a") as f:
    f.write("apt-get " + " ".join(sys.argv[1:]) + "\n")
if "install" in sys.argv:
    if os.environ.get("FAKE_APT_FAIL"):
        sys.stderr.write("E: Unable to locate package\n")
        sys.exit(100)
    p = os.path.join(st, "dpkg.json")
    inst = json.load(open(p))
    inst += [a for a in sys.argv[sys.argv.index("install") + 1:] if not a.startswith("-")]
    json.dump(sorted(set(inst)), open(p, "w"))
'''

# The read-only root of a box (issue 1615): a remount really takes the write bit off /etc and /usr of the fake root,
# so a write outside the window fails the way it does on the box. Both media-box installers' tests use it.
RO_MOUNT = r"""
import json, os, sys
st, root = os.environ["FAKE_STATE"], os.environ["FAKE_ROOT"]
a = " ".join(sys.argv[1:])
open(st + "/log", "a").write("mount " + a + "\n")
if "remount,ro" in a and os.path.exists(st + "/ro-busy"):
    sys.exit("mount: /: mount point is busy.")
held = st + "/ro-held-by"  # a unit that runs a replaced file: busy until it is stopped
if "remount,ro" in a and os.path.exists(held):
    unit, units = open(held).read(), json.load(open(st + "/units.json"))  # the two installers' fakes keep units differently
    if unit in units.get("active", []) or units.get(unit, {}).get("active") == "active":
        sys.exit("mount: /: mount point is busy.")
mode = "ro" if "remount,ro" in a else "rw"
for top in ("etc", "usr"):
    for d, _, fs in os.walk(os.path.join(root, top), topdown=(mode == "rw")):
        for p in [d] + [os.path.join(d, f) for f in fs]:
            if not os.path.islink(p):
                m = os.stat(p).st_mode & 0o7777
                os.chmod(p, (m | 0o200) if mode == "rw" else (m & ~0o222))
open(st + "/root-options", "w").write(mode + ",relatime\n")
"""


def starts_outside_the_window(log):
    """True when no start/restart happened between a rw and the next ro remount."""
    rw = False
    for ln in log:
        if ln.startswith("mount "):
            rw = "remount,rw" in ln
        elif rw and ln.startswith(("systemctl start", "systemctl restart")):
            return False
    return not rw


_SYSTEMCTL = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]
p = os.path.join(st, "units.json")
u = json.load(open(p))
args = [a for a in sys.argv[1:] if a != "--quiet"]
with open(os.path.join(st, "log"), "a") as f:
    f.write("systemctl " + " ".join(sys.argv[1:]) + "\n")
verb = args[0]
unit = args[-1] if len(args) > 1 else ""
def save():
    json.dump(u, open(p, "w"))
if verb == "is-enabled":
    print("enabled" if unit in u["enabled"] else "disabled")
    sys.exit(0 if unit in u["enabled"] else 1)
if verb == "is-active":
    up = unit in u["active"]
    if "--quiet" not in sys.argv:
        print("active" if up else "inactive")
    sys.exit(0 if up else 3)
if verb == "enable":
    u["enabled"] = sorted(set(u["enabled"] + [unit])); save(); sys.exit(0)
if verb in ("start", "restart"):
    if os.environ.get("FAKE_UNIT_DIES") and unit == "vdisplay.service":
        u["active"] = [x for x in u["active"] if x != unit]; save(); sys.exit(0)
    u["active"] = sorted(set(u["active"] + [unit])); u.setdefault("starts", []).append(verb + " " + unit); save(); sys.exit(0)
if verb == "stop":
    u["active"] = [x for x in u["active"] if x != unit]; save(); sys.exit(0)
if verb == "daemon-reload":
    sys.exit(0)
if verb == "show":
    print("ActiveState=active\nSubState=running\nMainPID=4242\nNRestarts=0")
    sys.exit(0)
sys.stderr.write("fake systemctl: unexpected " + " ".join(sys.argv[1:]) + "\n")
sys.exit(97)
'''

_AMIXER = r'''
import os, sys
st = os.environ["FAKE_STATE"]
args = sys.argv[1:]
card = args[args.index("-c") + 1]
spec = args[-1]
fields = dict(kv.split("=", 1) for kv in spec.split(","))
path = os.path.join(st, "eld", f"{card}-{fields.get('device')}")
if args[2] != "cget" or fields.get("name") != "ELD" or not os.path.exists(path):
    sys.stderr.write(f"amixer: Cannot find the given element from control hw:{card}\n")
    sys.exit(1)
h = open(path).read().strip()
vals = ",".join("0x" + h[i:i + 2] for i in range(0, len(h), 2))
print(f"numid=12,iface=PCM,name='ELD',device={fields['device']}")
print(f"  ; type=BYTES,count={len(h) // 2}")
print(f"  : values={vals}")
'''

_TIMEOUT = r'''
import os, sys
st = os.environ["FAKE_STATE"]
peer = sys.argv[-1]
with open(os.path.join(st, "log"), "a") as f:
    f.write("probe " + peer + "\n")
if "/dev/tcp/" not in " ".join(sys.argv):
    sys.stderr.write("fake timeout: only the peer probe is expected\n")
    sys.exit(97)
sys.exit(0 if peer in os.environ.get("FAKE_PEERS_UP", "").split() else 1)
'''

_BOX_SSHPASS = r'''
import os, sys
st = os.environ["FAKE_STATE"]
args = sys.argv[1:]
if args[:1] == ["-p"]:
    args = args[2:]
with open(os.path.join(st, "log"), "a") as f:
    f.write("box-sshpass " + " ".join(args) + "\n")
sys.stderr.write("ssh: connect to host port 22: Connection refused\n")
sys.exit(1)
'''

_CURL_WRAP = '''#!/bin/bash
echo "curl $*" >> "$FAKE_STATE/log"
exec {real} "$@"
'''

REAL_TOOLS = ("mktemp", "rm", "cat", "readlink", "sha256sum", "chmod", "install", "mkdir", "mv", "cmp", "od",
              "tr", "grep", "sed", "sleep", "head", "tail", "ls", "awk", "cut", "sort", "cp", "env")
ALL_PACKAGES = ["avahi-daemon", "libavahi-client3", "libavahi-common3", "libasound2t64", "alsa-utils", "curl",
                "ca-certificates"]
APLAY_L = """null
    Discard all samples (playback) or generate zero samples (capture)
default
    Default ALSA Output (currently PipeWire Media Server)
hw:CARD=PCH,DEV=0
    HDA Intel PCH, ALC233 Analog
    Direct hardware device without any conversions
hw:CARD=PCH,DEV=3
    HDA Intel PCH, HDMI 0
    Direct hardware device without any conversions
hdmi:CARD=PCH,DEV=0
    HDA Intel PCH, HDMI 0
    HDMI Audio Output
hdmi:CARD=PCH,DEV=1
    HDA Intel PCH, HDMI 1
    HDMI Audio Output
hdmi:CARD=PCH,DEV=2
    HDA Intel PCH, HDMI 2
    HDMI Audio Output
"""


def fake_binary(version):
    return f'#!/bin/bash\n[ "${{1:-}}" = --version ] && {{ echo "vdisplay {version}"; exit 0; }}\nexit 0\n'


class Box:
    """The fake media box. `root` = rw | ro; `elds` = {(card, device): hex or ''}; `edid` = hex for HDMI-A-1."""

    def __init__(self, tmp, root_mode="rw", ndi=True, installed=None, edid=None, elds=None, arch="x86_64",
                 enabled=("avahi-daemon.service",), active=("avahi-daemon.service",)):
        self.tmp = Path(tmp)
        self.root = self.tmp / "root"
        self.stub = self.tmp / "stub"
        self.state = self.tmp / "state"
        for d in (self.root, self.stub, self.state, self.state / "eld"):
            d.mkdir(parents=True, exist_ok=True)
        (self.state / "log").write_text("")
        (self.state / "root-options").write_text(("rw" if root_mode == "rw" else "ro") + ",relatime,errors=remount-ro\n")
        (self.state / "arch").write_text(arch + "\n")
        (self.state / "dpkg.json").write_text(json.dumps(list(ALL_PACKAGES if installed is None else installed)))
        (self.state / "units.json").write_text(json.dumps({"enabled": list(enabled), "active": list(active)}))
        (self.state / "aplay-L").write_text(APLAY_L)
        drm = self.root / "sys" / "class" / "drm"
        for name, status, e in (("card1-HDMI-A-1", "connected", fixture_1424("edid", "benq-hdmi0") if edid is None else edid),
                                ("card1-HDMI-A-2", "disconnected", "")):
            (drm / name).mkdir(parents=True)
            (drm / name / "status").write_text(status + "\n")
            (drm / name / "edid").write_bytes(bytes.fromhex(e))
        (drm / "card1").mkdir()
        (self.root / "dev" / "dri").mkdir(parents=True)
        (self.root / "dev" / "dri" / "card1").write_text("")
        cpu = self.root / "sys" / "devices" / "system" / "cpu"
        cpu.mkdir(parents=True)
        (cpu / "online").write_text("0-1\n")
        snd = self.root / "proc" / "asound" / "card0"
        snd.mkdir(parents=True)
        (snd / "id").write_text("PCH\n")
        for d in (0, 3, 7, 8):
            (snd / f"pcm{d}p").mkdir()
        default_elds = {(0, 3): fixture_1424("eld", "benq-card0-pcm3"), (0, 7): "", (0, 8): ""}
        for (c, d), h in (default_elds if elds is None else elds).items():
            (self.state / "eld" / f"{c}-{d}").write_text(h)
        if ndi:
            nd = self.root / "usr" / "lib" / "ndi"
            nd.mkdir(parents=True)
            (nd / "libndi.so.6.3.2").write_text("fake libndi\n")
            (nd / "libndi.so.6").symlink_to("libndi.so.6.3.2")
        self._put("findmnt", '#!/bin/bash\ncat "$FAKE_STATE/root-options"\n')
        self._put("mount", f"#!{sys.executable}\n{RO_MOUNT}")
        self._put("sync", "#!/bin/bash\nexit 0\n")
        self._put("uname", '#!/bin/bash\ncat "$FAKE_STATE/arch"\n')
        self._put("id", '#!/bin/bash\necho 0\n')
        self._put("hostname", '#!/bin/bash\necho mediabox-test\n')
        self._put("aplay", '#!/bin/bash\n[ "$1" = -L ] && cat "$FAKE_STATE/aplay-L"\n')
        for name, body in (("dpkg-query", _DPKG_QUERY), ("apt-get", _APT_GET), ("systemctl", _SYSTEMCTL),
                           ("amixer", _AMIXER), ("timeout", _TIMEOUT), ("sshpass", _BOX_SSHPASS)):
            self._put(name, f"#!{sys.executable}\n{body}")
        self._put("curl", _CURL_WRAP.format(real=shutil.which("curl", path="/usr/bin:/bin")))
        for tool in REAL_TOOLS:
            real = shutil.which(tool, path="/usr/bin:/bin")
            assert real, f"{tool} not found on this host"
            (self.stub / tool).symlink_to(real)

    def _put(self, name, body):
        p = self.stub / name
        p.write_text(body)
        p.chmod(0o755)

    def env(self, **more):
        e = {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "FAKE_ROOT": str(self.root), "HOME": str(self.state),
             "TMPDIR": str(self.tmp), "LC_ALL": "C.UTF-8"}
        e.update({k: v for k, v in more.items() if v is not None})
        return e

    def log(self):
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln]

    def units(self):
        return json.loads((self.state / "units.json").read_text())

    def packages(self):
        return json.loads((self.state / "dpkg.json").read_text())

    def path(self, rel):
        return self.root / rel.lstrip("/")

    def read_only(self):
        """The root of this box is mounted ro from now on."""
        subprocess.run([str(self.stub / "mount"), "-o", "remount,ro", "/"], env=self.env(), check=True)
        (self.state / "log").write_text("")

    def read_only_held(self):
        """The same, before anything was replaced: the holder starts to matter with the installer's first write."""
        held = self.state / "ro-held-by"
        unit = held.read_text()
        held.unlink()
        self.read_only()
        held.write_text(unit)

    def written(self):
        """Every regular file and link under the box root that the installer may write, relative."""
        out = []
        for rel in ("usr/local/bin/vdisplay", "etc/systemd/system/vdisplay.service", "etc/vstack/vdisplay.json"):
            if self.path(rel).exists():
                out.append(rel)
        return out


def make_mirror(tmp, tag, binary=None, unit=True):
    """The release as file:// serves it: <mirror>/<tag>/{vdisplay-x86_64-linux, vdisplay.service}."""
    d = Path(tmp) / "mirror" / tag
    d.mkdir(parents=True)
    if binary is not None:
        (d / "vdisplay-x86_64-linux").write_text(binary)
    if unit:
        shutil.copy(FIX / "vdisplay.service", d / "vdisplay.service")
    return d.parent


def sha256(text):
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


_SSHPASS = r'''
import json, os, subprocess, sys
fake = os.environ["FAKE_DIR"]
args = sys.argv[1:]
with open(fake + "/calls", "a") as f:
    f.write(" ".join(args) + "\n")
    f.write("SSHPASS-set " + ("yes" if os.environ.get("SSHPASS") else "no") + "\n")
if os.environ.get("FAKE_UNREACHABLE"):
    sys.stderr.write("ssh: connect to host port 22: No route to host\n")
    sys.exit(255)
cmd = args[-1]
staged = "/tmp/vdisplay-install.Ab12Cd"
mapped = fake + "/boxtmp/vdisplay-install.Ab12Cd"
if cmd == "true":
    sys.exit(0)
if cmd.startswith("umask 077 && f=") and "mktemp /tmp/vdisplay-install.XXXXXX" in cmd:
    os.makedirs(fake + "/boxtmp", exist_ok=True)
    open(mapped, "w").write(sys.stdin.read())
    os.chmod(mapped, 0o600)
    print(staged)
    sys.exit(0)
if cmd in ('sudo -S -p "" bash ' + staged, "bash " + staged):
    if cmd.startswith("sudo"):
        open(fake + "/sudo-stdin", "w").write(sys.stdin.readline())
    env = json.load(open(fake + "/box-env.json"))
    r = subprocess.run(["/bin/bash", mapped], env=env, stdin=subprocess.DEVNULL)
    sys.exit(r.returncode)
if cmd.startswith("cat /etc/vstack/vdisplay.json"):
    if os.environ.get("FAKE_CFG_READ_FAILS"):
        sys.exit(255)
    root = os.environ["VDISPLAY_INSTALL_ROOT"]
    sys.exit(subprocess.run(["/bin/sh", "-c", cmd.replace("/etc/vstack/", root + "/etc/vstack/")]).returncode)
if cmd == "rm -f -- " + staged:
    if os.path.exists(mapped):
        os.remove(mapped)
    sys.exit(0)
sys.stderr.write("fake sshpass: unexpected " + cmd + "\n")
sys.exit(97)
'''

_HTTP_CURL = r'''
import os, sys
fake = os.environ["FAKE_DIR"]
args = sys.argv[1:]
with open(fake + "/http", "a") as f:
    f.write(" ".join(args) + "\n")
url = args[-1]
out = args[args.index("-o") + 1]
if os.environ.get("FAKE_HTTP_DOWN"):
    sys.stderr.write("curl: (7) Failed to connect\n")
    sys.exit(7)
if url.endswith(":8898/status"):
    mode = os.environ.get("FAKE_DSYNC", "locked")
    if mode == "missing":
        sys.stderr.write("curl: (7) Failed to connect\n")
        sys.exit(7)
    open(out, "w").write('{"is_locked": %s, "version": "1.35.24"}' % ("true" if mode == "locked" else "false"))
    sys.exit(0)
if url.endswith("/api/status"):
    seq = sorted(os.listdir(fake + "/status"))
    n = int(open(fake + "/status-n").read()) if os.path.exists(fake + "/status-n") else 0
    open(fake + "/status-n", "w").write(str(n + 1))
    open(out, "w").write(open(fake + "/status/" + seq[min(n, len(seq) - 1)]).read())
    sys.exit(0)
if url.endswith("/api/sources"):
    if not os.path.exists(fake + "/sources.json"):
        sys.stderr.write("curl: (22) The requested URL returned error: 503\n")
        sys.exit(22)
    open(out, "w").write(open(fake + "/sources.json").read())
    sys.exit(0)
sys.stderr.write("fake curl: unexpected " + url + "\n")
sys.exit(97)
'''


def status(n, key="HDMI-A-1", source=SOURCE, pcm="hdmi:CARD=PCH,DEV=0", version=None, health="ok",
           problems=(), connected=None, window=True, moving=True, config_error=None, sound="ndi"):
    """vdisplay's GET /api/status after N reads: counters grow with N when MOVING."""
    version = version or pin_values()["VDISPLAY_RELEASE_TAG"][1:]
    k = n if moving else 1
    rates = {"video_received_fps": 59.9, "video_presented_fps": 59.9, "video_dropped_ps": 0.0,
             "audio_frames_ps": 46.9, "audio_underruns_ps": 0.0, "minor_faults_ps": 3.0, "cpu_pct": 41.0,
             "draw_median_us": None, "draw_p99_us": None}
    screen = {"health": health, "problems": list(problems), "enabled": True,
              "output": "/dev/dri/card1 HDMI-A-1 1920x1080@60", "ndi_connected": True,
              "ndi_source_name": source if connected is None else connected, "ndi_color": "UYVY_BGRA",
              "ndi_bandwidth": "full", "output_format": "UYVY",
              "totals": {"video_received": 600 * k, "video_presented": 598 * k, "video_dropped": 2,
                         "video_unreadable": 0, "audio_frames": 470 * k if sound == "ndi" else 0, "audio_underruns": 0,
                         "audio_overruns": 0, "audio_reopen_drops": 0, "av_corrections": 1},
              "rates": rates, "av_offset_ms": 4.2, "sound_delay_ms": 88.0, "picture_delay_ms": 84.0,
              "picture_hold_ms": 20.0, "limiter_reduction_db": 0.0,
              "window": ({"secs": 5.0, "rates": rates, "av_offset_ms": 4.0} if window and n >= 2 else None)}
    cfg = {"version": 2, "cpus": [0, 1], "screens": {key: {"enabled": True,
                                                            "video": {"ndi_source": source, "bandwidth": "full"},
                                                            "audio": {"source": sound, "pcm": pcm},
                                                            "output": {"card": "/dev/dri/card1", "mode": "auto"}}}}
    return {"app": "vdisplay", "version": version, "run_id": "19abc-4242", "health": health,
            "problems": [f"{key}: {p}" for p in problems], "config": cfg, "config_error": config_error,
            "console_error": None, "cpu_pct": 41.0, "minor_faults_ps": 3.0, "cpus": [0, 1], "cpus_error": None,
            "listing_busy_s": None, "screens": {key: screen},
            "receivers": [{"source": source, "bandwidth": "full", "connected": source, "screens": [key]}]}


def sources(pcm="hdmi:CARD=PCH,DEV=0", key="HDMI-A-1"):
    return {"ndi": [{"name": SOURCE, "address": "10.77.9.202:5961"}],
            "pcms": ["default", "hw:CARD=PCH,DEV=3", pcm],
            "cards": [{"path": "/dev/dri/card1", "connectors": [
                {"name": key, "connected": True, "modes": ["1920x1080@60"]},
                {"name": "HDMI-A-2", "connected": False, "modes": []}]}],
            "errors": []}


class Cli:
    """dev1: a scratch tree (scripts/ = links to every real file, a real test pin), fake sshpass + curl."""

    def __init__(self, tmp, box, binary_version=None, binary_sha=None, statuses=None, src=None):
        self.tmp = Path(tmp)
        self.box = box
        real = pin_values()
        self.tag = real["VDISPLAY_RELEASE_TAG"]
        self.binary = fake_binary(binary_version or self.tag[1:])
        self.tree = self.tmp / "tree"
        scripts = self.tree / "scripts"
        scripts.mkdir(parents=True)
        for entry in (REPO / "scripts").iterdir():
            if entry.name not in ("vdisplay-release.pin", "mediabox-net.sh", "mediabox-dante-filter.sh",
                                  "vdisplay-screens.txt"):
                (scripts / entry.name).symlink_to(entry)
        # the declared-off rule keeps its test box: besiedka's committed row with its sound off (the real row plays
        # the NDI sound since 18.12.2026; tests/python/test_vdisplay_install_1598.py pins that row on its own)
        rows = (REPO / "scripts" / "vdisplay-screens.txt").read_text()
        rows = re.sub(r"^(mediabox-besiedka-snv \| [^|]+\| [^|]+\| )[^|]+\|", r"\1off |", rows, flags=re.M)
        assert "mediabox-besiedka-snv | HDMI-A-1 | STRIH-SNV (2ME PGM) | off |" in rows
        (scripts / "vdisplay-screens.txt").write_text(rows)
        # the network verify is its own program over its own ssh (test_mediabox_net_1598.py runs the real one)
        (scripts / "mediabox-net.sh").write_text(
            '#!/bin/bash\necho "$* pw=${BOX_PW:-}" >>"$FAKE_DIR/net-calls"\nexit "${FAKE_NET_RC:-0}"\n')
        (scripts / "mediabox-net.sh").chmod(0o755)
        # so is the Dante leg's (test_mediabox_dante_filter_1598.py)
        (scripts / "mediabox-dante-filter.sh").write_text(
            '#!/bin/bash\necho "$* pw=${BOX_PW:-}" >>"$FAKE_DIR/dante-calls"\nexit "${FAKE_DANTE_RC:-0}"\n')
        (scripts / "mediabox-dante-filter.sh").chmod(0o755)
        (scripts / "vdisplay-release.pin").write_text(
            f"VDISPLAY_RELEASE_TAG={self.tag}\nVDISPLAY_BINARY_SHA256={binary_sha or sha256(self.binary)}\n"
            f"VDISPLAY_UNIT_SHA256={real['VDISPLAY_UNIT_SHA256']}\n")
        self.fake = self.tmp / "dev1"
        (self.fake / "status").mkdir(parents=True)
        (self.fake / "bin").mkdir()
        for name, body in (("sshpass", _SSHPASS), ("curl", _HTTP_CURL)):
            p = self.fake / "bin" / name
            p.write_text(f"#!{sys.executable}\n{body}")
            p.chmod(0o755)
        (self.fake / "box-env.json").write_text(json.dumps(box.env()))
        self.set_status(statuses if statuses is not None else [status(i) for i in range(1, 4)], src)

    def set_status(self, seq, src=None):
        for p in (self.fake / "status").iterdir():
            p.unlink()
        for i, s in enumerate(seq):
            (self.fake / "status" / f"{i:03d}.json").write_text(json.dumps(s))
        (self.fake / "status-n").unlink(missing_ok=True)
        if src is not False:
            (self.fake / "sources.json").write_text(json.dumps(src or sources()))
        elif (self.fake / "sources.json").exists():
            (self.fake / "sources.json").unlink()

    def mirror(self, binary=True, unit=True, binary_text=None):
        return make_mirror(self.tmp, self.tag, (binary_text or self.binary) if binary else None, unit)

    def mirror_again(self):
        return self.tmp / "mirror"

    def run(self, *args, mirror=None, **env):
        e = {"PATH": f"{self.fake / 'bin'}:/usr/bin:/bin", "HOME": str(self.tmp), "FAKE_DIR": str(self.fake),
             "TMPDIR": str(self.tmp), "LC_ALL": "C.UTF-8", "VDISPLAY_INSTALL_ROOT": str(self.box.root),
             "VDISPLAY_READBACK_TRIES": "6", "VDISPLAY_READBACK_INTERVAL_S": "0"}
        if mirror is not None:
            e["VDISPLAY_RELEASE_URL"] = "file://" + str(mirror)
        box_env = {k: env.pop(k) for k in BOX_ENV if k in env}
        (self.fake / "box-env.json").write_text(json.dumps(self.box.env(**box_env)))
        e.update({k: v for k, v in env.items() if v is not None})
        return subprocess.run(["bash", str(self.tree / "scripts" / "vdisplay-install.sh"), *args], env=e,
                              capture_output=True, text=True, timeout=120)

    def calls(self):
        p = self.fake / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def http(self):
        p = self.fake / "http"
        return p.read_text().splitlines() if p.exists() else []


# what the box's own stubs read (the program runs with the box's env, never the CLI's)
BOX_ENV = ("FAKE_PEERS_UP", "FAKE_APT_FAIL", "FAKE_UNIT_DIES")

APPLY = ("--apply", "--box", "10.77.8.118", "--screen", f"HDMI-A-1={SOURCE}", "--audio", "auto", "--cpus", "0,1")
PLAN = ("--plan",) + APPLY[1:]
