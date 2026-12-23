"""Issue 1575 -- the on-box collector of the live "stream output zero-loss" verdict.

`GET :8899/stream-output.json` (bundle-state-server.py) serves `OutputCollector.payload()`: a sliding
window (scripts/stream_output_verdict.WINDOW_S, 300 s) of what leaves this OBS box and what each local
consumer receives, plus the verdict `stream_output_verdict.grade` computes over it. A request reads the
window from memory -- it costs no gather.

A sampler thread (every SAMPLE_S) reads only CHEAP, LOCAL sources (issue 1567: one collector per box,
read over HTTP; no ssh, no OBS-WebSocket, never a whole-log read):
  * the NEW lines of the newest OBS log (bundle_state_video.LogCursor; the first read starts
    START_TAIL_BYTES before the end): `program-render-audit:`, `genlock-fifo audit '<input>':`,
    `[distroav] jxs-source '<input>':` and `audio-telemetry #800 mix:` lines, each timestamped;
  * restreamer's own status (`127.0.0.1:8910/api/v1/status`, `inpoint.details.ingest_gaps`, local HTTP);
  * the stream monitor's state file (`$XDG_RUNTIME_DIR/strih-stream-monitor.json`, VLC's own counters);
  * the network card of the default route (/proc/net/route, its ifindex and carrier_changes in sysfs);
  * `nvidia-smi --query-gpu` (every GPU_EVERY_S, `nice -n 19`, GPU_TIMEOUT_S bound).
Each sample's own wall cost is kept (`collector.sample_ms_*`) so the claim "the monitoring causes no
loss" is a live read. The sampler never raises out of its loop.
"""
from __future__ import annotations

import collections
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import bundle_state_status
import bundle_state_video
import bundle_state_video_nodes
import stream_output_verdict as sov
from bundle_state_serverlog import log

SAMPLE_S = 10.0
GPU_EVERY_S = 30.0
GPU_TIMEOUT_S = 5.0
HTTP_TIMEOUT_S = 2.0
VLC_STALE_S = 30.0               # the monitor writes its state at least every 5 s
START_TAIL_BYTES = 1024 * 1024   # ~20 min of log: the window needs 5
KEEP_S = sov.WINDOW_S + 60.0
RESTREAMER_STATUS_URL = "http://127.0.0.1:8910/api/v1/status"
VLC_STATE_NAME = "strih-stream-monitor.json"

_RENDER = re.compile(r"program-render-audit: render_fps=([0-9.]+) target_fps=([0-9.]+) "
                     r"avg_frame_ms=([0-9.]+) lagged=(\d+)(?: total=\d+ skipped=(\d+))?")
# The same line bundle_state_audio's _AUDIO_MIX_LATE_RE reads (issue 1460); the test pins both read it alike.
_MIX = re.compile(r"audio-telemetry #800 mix: frozen=(\d) mixed_late=(\d+)")
# issue 1553: OBS's own count of its NDI output(s), a line per output every 5 s
_NDI_OUTPUT = re.compile(r"genlock-ndi-output audit '([^']*)': (.*)")
_NDI_OUTPUT_KEPT = ("offered", "dropped", "connections")
_AUDIT_KEPT = ("received",) + sov.AUDIT_LOSS_FIELDS
_GPU_FIELDS = ("pstate", "clocks.gr", "clocks.max.gr", "utilization.gpu") + tuple(
    "clocks_event_reasons." + r for r in sov.GPU_THROTTLE_REASONS) + ("clocks_event_reasons.gpu_idle",)


def node_role(node, venues=None):
    """The fleet role ('stream' / 'strih') of NODE from the generated node list, None when unknown."""
    venues = bundle_state_video_nodes.VENUES if venues is None else venues
    for nodes in venues.values():
        for n in nodes:
            if n.get("name") == node:
                return n.get("role")
    return None


def parse_gpu_csv(text):
    """One GPU row from `nvidia-smi --query-gpu=<_GPU_FIELDS> --format=csv,noheader,nounits`."""
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    cells = [c.strip() for c in first.split(",")]
    # the trailing gpu_idle cell (issue 1575, 7.12.2026) is optional: a row without it is read as busy
    if len(cells) not in (len(_GPU_FIELDS), len(_GPU_FIELDS) - 1):
        return {"ok": False, "error": f"unexpected nvidia-smi output: {first[:120]!r}"}
    reasons = [r for r, c in zip(sov.GPU_THROTTLE_REASONS, cells[4:4 + len(sov.GPU_THROTTLE_REASONS)])
               if c.lower() == "active"]
    has_idle = len(cells) == len(_GPU_FIELDS)
    try:
        clock, clock_max, util = int(float(cells[1])), int(float(cells[2])), int(float(cells[3]))
    except ValueError:
        return {"ok": False, "error": f"unexpected nvidia-smi output: {first[:120]!r}"}
    return {"ok": True, "pstate": cells[0], "clock_mhz": clock, "clock_max_mhz": clock_max, "util_pct": util,
            "reasons": reasons, **({"idle": cells[-1].lower() == "active"} if has_idle else {})}


def has_nvidia_display(sysfs="/sys"):
    """True when a PCI display-class device (class 0x03*) has the NVIDIA vendor id 0x10de."""
    base = os.path.join(sysfs, "bus", "pci", "devices")
    try:
        names = os.listdir(base)
    except OSError:
        return True   # unreadable: never claim the GPU is absent
    for name in names:
        try:
            with open(os.path.join(base, name, "vendor")) as v, open(os.path.join(base, name, "class")) as c:
                if v.read().strip().lower() == "0x10de" and c.read().strip().lower().startswith("0x03"):
                    return True
        except OSError:
            continue
    return False


def read_gpu(run=subprocess.run, sysfs="/sys"):
    exe = shutil.which("nvidia-smi")
    if not exe:
        if os.name == "posix" and not has_nvidia_display(sysfs):
            # issue 1575: an AMD-only stream box (stream-pp) has no GPU to grade -- n/a, never unread
            return {"ok": False, "absent": True, "error": "no NVIDIA GPU on this box"}
        return {"ok": False, "error": "nvidia-smi not found"}
    cmd = [exe, "--query-gpu=" + ",".join(_GPU_FIELDS), "--format=csv,noheader,nounits"]
    if os.name == "posix" and shutil.which("nice"):
        cmd = ["nice", "-n", "19"] + cmd
    try:
        r = run(cmd, capture_output=True, text=True, timeout=GPU_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"nvidia-smi took over {GPU_TIMEOUT_S:.0f} s"}
    except OSError as e:
        return {"ok": False, "error": f"nvidia-smi: {e}"}
    if r.returncode != 0:
        return {"ok": False, "error": f"nvidia-smi rc {r.returncode}: {(r.stderr or r.stdout).strip()[:160]}"}
    return parse_gpu_csv(r.stdout)


def read_network(proc="/proc", sysfs="/sys"):
    """The card of the default route: a new ifindex = it left the bus and came back (issue 1553)."""
    try:
        with open(os.path.join(proc, "net", "route"), encoding="ascii") as f:
            rows = [line.split() for line in f]
    except OSError as e:
        return {"ok": False, "absent": True, "error": f"no routes to read: {e}"}
    iface = next((r[0] for r in rows if len(r) > 1 and r[1] == "00000000"), None)
    if iface is None:
        return {"ok": False, "error": "no default route"}
    card = {}
    for key in ("ifindex", "carrier_changes"):
        try:
            with open(os.path.join(sysfs, "class", "net", iface, key), encoding="ascii") as f:
                card[key] = int(f.read())
        except (OSError, ValueError) as e:
            return {"ok": False, "error": f"{iface}: {e}"}
    return {"ok": True, "iface": iface, **card}


def parse_restreamer_status(body):
    inpoint = (body or {}).get("inpoint") or {}
    details = inpoint.get("details") or {}
    gaps = details.get("ingest_gaps")
    if not isinstance(gaps, dict):
        return {"ok": False, "error": "no inpoint.details.ingest_gaps in the restreamer status"}
    row = {"ok": True, "connected": bool(details.get("rtmp_connected"))}
    for k in sov.RESTREAMER_LOSS_FIELDS + ("arrival_gap_max_ms",):
        row[k] = gaps.get(k)
    return row


def read_restreamer(url=RESTREAMER_STATUS_URL, opener=urllib.request.urlopen):
    try:
        with opener(url, timeout=HTTP_TIMEOUT_S) as r:
            return parse_restreamer_status(json.loads(r.read().decode("utf-8", "replace")))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": f"{url}: {e}"}


def default_vlc_state_file():
    """The stream monitor's `%t/strih-stream-monitor.json` (systemd --user %t = XDG_RUNTIME_DIR)."""
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or (f"/run/user/{os.getuid()}" if hasattr(os, "getuid") else "")
    return os.path.join(run_dir, VLC_STATE_NAME) if run_dir else ""


PROGRAM_AUDIO_MARKER = "~/.config/camera-box/program-audio-sampler.test-mode"  # the sampler unit's ExecCondition


def default_program_audio_file():
    """What the program-audio sampler of this box writes every 2 s (program_audio_sampler.default_serve_dir)."""
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or (f"/run/user/{os.getuid()}" if hasattr(os, "getuid") else "")
    return os.path.join(run_dir, "program-audio-sampler", "program-audio.json") if run_dir else ""


def read_program_audio(path, marker):
    """(epoch of the measurement, dBFS or None), None on a box without the sampler or with an unreadable file, and
    without MARKER: rig-mode.sh event removes it and stops the sampler, whose last file then says nothing."""
    if not os.path.exists(marker):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        rms = d.get("rms_dbfs")
        return (_dt.datetime.fromisoformat(d["ts_utc"].replace("Z", "+00:00")).timestamp(),
                None if rms is None else float(rms))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def read_vlc(path, now):
    if not path:
        return {"ok": False, "error": "no stream monitor state file on this box"}
    try:
        with open(path, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"{path}: {e}"}
    age = now - sov._num(st.get("updated_epoch_s"))
    if age > VLC_STALE_S:
        return {"ok": False, "error": f"the stream monitor state is {age:.0f} s old (monitor not running)"}
    return {"ok": True, "state": st.get("state"), "starts": st.get("starts"), "stats": st.get("vlc_stats") or {}}


def _epoch(iso):
    try:
        return _dt.datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except ValueError:
        return 0.0


class OutputCollector:
    """The window. `sample(now)` is the sampler's one pass; `payload(now)` the served JSON."""

    def __init__(self, node, log_dir, restreamer_url=None, vlc_state_file=None,
                 gpu_reader=read_gpu, restreamer_reader=read_restreamer, network_reader=read_network, clock=time.time,
                 release_file=bundle_state_status.RELEASE_FILE, identity_file=bundle_state_status.MACHINE_FILE,
                 program_audio_file=None):
        self.program_audio_file = default_program_audio_file() if program_audio_file is None else program_audio_file
        self.program_audio_marker = os.path.expanduser(PROGRAM_AUDIO_MARKER)
        self.node, self.log_dir, self.role = node, log_dir, node_role(node)
        self.restreamer_url = restreamer_url or os.environ.get("BUNDLE_STATE_RESTREAMER_URL") or RESTREAMER_STATUS_URL
        self.vlc_state_file = default_vlc_state_file() if vlc_state_file is None else vlc_state_file
        self.gpu_reader, self.restreamer_reader, self.clock = gpu_reader, restreamer_reader, clock
        self.network_reader = network_reader
        self.lock = threading.Lock()
        self.cursor = bundle_state_video.LogCursor(start_tail_bytes=START_TAIL_BYTES)
        self.log_clock = bundle_state_video._Clock(None)
        self.started = clock()
        self.run_start = 0.0
        self.series = {k: collections.deque() for k in ("render", "mix", "gpu", "restreamer", "vlc", "network")}
        self.inputs = collections.defaultdict(collections.deque)
        self.jxs = collections.defaultdict(collections.deque)
        self.ndi_output = collections.defaultdict(collections.deque)
        self.last_gpu = None
        self.samples, self.sample_ms_last, self.sample_ms_max, self.errors = 0, 0.0, 0.0, 0
        self.thread = None
        # issue 1600: the contract status, fed by this pass
        self.status = bundle_state_status.ObsStatus(node, self.role, release_file, identity_file)
        self.sample_now = clock()

    # -- the log ----------------------------------------------------------------------------------
    def feed_line(self, line):
        if "program-render-audit:" in line:
            m = _RENDER.search(line)
            if m:
                self._log_row(line, self.series["render"], render_fps=float(m.group(1)),
                              target_fps=float(m.group(2)), avg_frame_ms=float(m.group(3)),
                              lagged=int(m.group(4)),
                              skipped=None if m.group(5) is None else int(m.group(5)))
            return
        m = bundle_state_video._AUDIT.search(line)
        if m:
            if m.group(1) in sov.PROGRAM_INPUTS:
                f = bundle_state_video._fields(line[m.end():])
                if "received" in f:
                    self._log_row(line, self.inputs[m.group(1)], **{k: f[k] for k in _AUDIT_KEPT if k in f})
            return
        m = bundle_state_video._JXS_SRC.search(line)
        if m:
            if m.group(1) in sov.PROGRAM_INPUTS:
                f = bundle_state_video._fields(line[m.end():])
                self._log_row(line, self.jxs[m.group(1)], **{k: int(f.get(k, 0)) for k in sov.JXS_LOSS_FIELDS})
            return
        m = _NDI_OUTPUT.search(line)
        if m:
            f = dict(re.findall(r"(\w+)=(\d+)(?![\d.])", m.group(2)))
            if all(k in f for k in _NDI_OUTPUT_KEPT):
                self._log_row(line, self.ndi_output[m.group(1)], **{k: int(f[k]) for k in _NDI_OUTPUT_KEPT})
            return
        if "#800 mix:" in line:
            m = _MIX.search(line)
            if m:
                self._log_row(line, self.series["mix"], frozen=int(m.group(1)), mixed_late=int(m.group(2)))

    def _line_epoch(self, line):
        """The epoch of a log line, None for a line without a time."""
        t = self.log_clock.when(line)
        if t is None:
            return None
        ts = t.timestamp()
        # A log that started on an earlier day, read from a tail start, counts no midnight it skipped:
        # the lines are written live, so the right day is the one nearest the sample's wall clock.
        return ts + round((self.sample_now - ts) / 86400.0) * 86400.0

    def _log_row(self, line, dq, **fields):
        ts = self._line_epoch(line)
        if ts is not None:
            dq.append(dict(t=ts, **fields))

    def _read_log(self):
        new_run, lines = self.cursor.read(self.log_dir)
        if new_run:
            self.log_clock = bundle_state_video._Clock(self.cursor.path)
            self.run_start = _epoch(bundle_state_video.run_start_of(self.cursor.path))
            self.inputs.clear()  # a new OBS run: its inputs and counters start over
            self.jxs.clear()
            self.ndi_output.clear()
            self.series["render"].clear()
            self.series["mix"].clear()
            self.status.new_run()
        for line in lines:
            self.feed_line(line)
            self.status.feed(line, self._line_epoch)

    # -- one pass ---------------------------------------------------------------------------------
    def sample(self, now=None):
        t0 = time.perf_counter()
        now = self.clock() if now is None else now
        # The slow reads (restreamer HTTP up to 2 s, nvidia-smi up to 5 s) run OUTSIDE the lock, so a
        # /stream-output.json request never waits on them; only the in-memory appends hold it.
        consumers = None
        if self.role == "stream":
            consumers = (dict(t=now, **self.restreamer_reader(self.restreamer_url)),
                         dict(t=now, **read_vlc(self.vlc_state_file, now)),
                         read_program_audio(self.program_audio_file, self.program_audio_marker))
        network = dict(t=now, **self.network_reader())
        gpu = None
        if self.last_gpu is None or now - self.last_gpu >= GPU_EVERY_S:
            self.last_gpu = now
            gpu = dict(t=now, **self.gpu_reader())
        with self.lock:
            self.sample_now = now
            self._read_log()  # the NEW bytes only (a tail cut on every new run), parsed into the deques
            if consumers is not None:
                self.series["restreamer"].append(consumers[0])
                self.series["vlc"].append(consumers[1])
                self.status.watch.feed_program(now, bool(consumers[0].get("connected")), consumers[2])
            if gpu is not None:
                self.series["gpu"].append(gpu)
            self.series["network"].append(network)
            self.status.watch.feed_network(now, network)
            self._prune(now)
            self.status.publish(now, self.cursor.path, self.run_start, list(self.series["render"]))
            self.samples += 1
            self.sample_ms_last = (time.perf_counter() - t0) * 1000.0
            self.sample_ms_max = max(self.sample_ms_max, self.sample_ms_last)

    def _prune(self, now):
        lo = now - KEEP_S
        for dq in list(self.series.values()) + [
                q for per_source in (self.inputs, self.jxs, self.ndi_output) for q in per_source.values()]:
            while dq and dq[0]["t"] < lo:
                dq.popleft()
        for per_source in (self.inputs, self.jxs, self.ndi_output):
            for name in [k for k, dq in per_source.items() if not dq]:
                del per_source[name]  # a source gone for a whole window leaves no empty key

    def payload(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            p = {"schema": sov.SCHEMA, "node": self.node, "role": self.role, "now_epoch": now,
                 "window_s": sov.WINDOW_S, "collector_start_epoch": self.started,
                 "run_start_epoch": self.run_start, "run_id": os.path.basename(self.cursor.path or "") or None,
                 "inputs": {k: list(v) for k, v in self.inputs.items()},
                 "jxs": {k: list(v) for k, v in self.jxs.items()},
                 "ndi_output": {k: list(v) for k, v in self.ndi_output.items()},
                 "collector": {"samples": self.samples, "sample_s": SAMPLE_S, "errors": self.errors,
                               "sample_ms_last": round(self.sample_ms_last, 1),
                               "sample_ms_max": round(self.sample_ms_max, 1)}}
            for k, dq in self.series.items():
                p[k] = list(dq)
        p["verdict"] = sov.grade(p, now=now)
        return p

    def status_document(self):
        """Issue 1600: `GET /api/status`, from the last pass's published facts (no lock, no read)."""
        return self.status.document(self.clock())

    # -- the thread -------------------------------------------------------------------------------
    def run_forever(self, stop=None):
        while stop is None or not stop.is_set():
            try:
                self.sample()
            except Exception as e:  # noqa: BLE001 - the sampler must outlive any one bad pass
                self.errors += 1
                log(f"WARNING: stream-output sample failed: {e!r}")
            if stop is not None:
                stop.wait(SAMPLE_S)
            else:
                time.sleep(SAMPLE_S)

    def start(self):
        self.thread = threading.Thread(target=self.run_forever, name="stream-output", daemon=True)
        self.thread.start()
        log(f"stream-output collector started (node={self.node}, role={self.role}, every {SAMPLE_S:.0f} s)")
