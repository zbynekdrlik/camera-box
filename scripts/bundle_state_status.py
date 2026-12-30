"""Issue 1600 -- `GET :8899/api/status`: the OBS of this box under dcontroller's rig-service contract, version 2
(dcontroller docs/rig-service-contract.md), so its Map shows the node's own health.

`ObsStatus` lives in the issue-1575 output collector (bundle_state_output.OutputCollector): each 10 s pass hands
it the log lines it read anyway (`feed`) and ends with `publish`, which stores ONE fact dict. `document(now)`
judges that dict (and obs-rig's last word, issue 1561) from memory: no lock, no gather, no OBS-WebSocket, so a hung pass never holds the answer; it
only ages it, and past STALE_S the answer says so. The contract's fields only; the rules are in `judge`.
"""
from __future__ import annotations

import collections
import json
import os

import bundle_state_video
import bundle_state_switch
import bundle_state_video_nodes
import bundle_state_watch
import stream_output_verdict as sov
from bundle_state_serverlog import log

MACHINE_FILE = "/etc/mediabox/machine.json"
RELEASE_FILE = "/opt/obs-genlock/OBS_RELEASE.txt"
SHUTDOWN_LINE = "==== Shutting down"  # OBS writes it when it closes on purpose, never when it crashes
RECENT_S = 60.0          # render and JPEG XS loss are judged over the last minute
LOG_SILENT_S = 30.0      # a running OBS logs every 5 s
STOP_S = 20.0            # an OBS that does not go is killed after 15 s (strih-obs-start.sh)
RENDER_SILENT_S = 30.0   # `program-render-audit` is written every 5 s by the render thread itself
STALE_S = 45.0           # a pass every 10 s + its bounded slow reads (2 s + 5 s), twice missed
RENDER_BROKEN_SHARE = 0.5  # under half of the target fps the program is broken, not just degraded
STARTING = "OBS práve štartuje, stav sa ešte zisťuje"
_RANK = {"ok": 0, "warn": 1, "bad": 2}


def read_release_tag(path):
    """The `tag=` of the installed OBS release (the file the machine service reads too), None when unreadable."""
    try:
        with open(path, encoding="utf-8") as fh:
            return next((ln[4:].strip() or None for ln in fh if ln.startswith("tag=")), None)
    except (OSError, ValueError):
        return None


def read_machine(path):
    """The contract's `machine` from the box's identity file, None when missing / invalid (never a hostname)."""
    try:
        with open(path, encoding="utf-8") as fh:
            m = json.load(fh)
        name, addresses = m["name"], m["addresses"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(name, str) or not name or not isinstance(addresses, list):
        return None
    return {"name": name, "addresses": addresses}


class ObsStatus:
    """The facts of the newest OBS run. `new_run` / `feed` / `publish` run in the collector's pass only;
    `document` runs in any request thread and reads just the published dict."""

    def __init__(self, node, role, release_file=RELEASE_FILE, identity_file=MACHINE_FILE):
        self.node, self.role = node, role
        self.release_file, self.identity_file = release_file, identity_file
        self.facts, self.said = None, None
        self.watch = bundle_state_watch.Watch(role)  # issue 1642: what the dev1 watchdogs know
        self.newest = ""
        self.switch = None  # issue 1561: obs-rig, set by the server where it is declared
        self.new_run()

    def new_run(self):
        self.inputs, self.received = {}, {}
        self.closed, self.seen_live, self.last_render = False, False, None
        self.watch.new_run()

    def feed(self, line, epoch_of):
        """One log line; EPOCH_OF(line) dates it (called only for a line that is kept)."""
        self.newest = line
        self.watch.feed(line, epoch_of)
        if "jxs-source '" in line:
            m = bundle_state_video._JXS_SRC.search(line)
            f = bundle_state_video._fields(line[m.end():]) if m else {}
            t = epoch_of(line) if "fps" in f and "frames" in f else None
            if t is None:
                return
            s = self.inputs.setdefault(m.group(1), {"delivered": False, "lost": collections.deque()})
            s.update(t=t, fps=f["fps"], frames=f["frames"], camera=int(f.get("camera", 0)) or s.get("camera", 0))
            s["delivered"] = s["delivered"] or f["frames"] > 0
            lost = sum(int(f.get(k, 0)) for k in sov.JXS_LOSS_FIELDS)
            if lost:
                s["lost"].append((t, lost))
        elif "genlock-fifo audit 'JXS " in line:
            # cumulative since the source started: an input that delivered before this server's tail start
            m = bundle_state_video._AUDIT.search(line)
            f = bundle_state_video._fields(line[m.end():]) if m else {}
            if f.get("received", 0) > 0:
                self.received[m.group(1)] = True
        elif SHUTDOWN_LINE in line:
            self.closed = True

    def _input_facts(self, name, s, now, settled):
        while s["lost"] and s["lost"][0][0] < now - RECENT_S:
            s["lost"].popleft()
        return {"name": name, "camera": s["camera"], "age": now - s["t"], "fps": s["fps"], "frames": s["frames"],
                "delivered": s["delivered"] or name in self.received,
                "lost": sum(n for t, n in s["lost"] if t >= settled)}

    def publish(self, now, log_path, run_start, render_rows):
        """The end of a pass: RENDER_ROWS = the collector's program-render rows of this run."""
        try:
            log_age = max(0.0, now - os.path.getmtime(log_path)) if log_path else None
        except OSError:
            log_age = None
        self.seen_live = self.seen_live or (log_age is not None and log_age <= LOG_SILENT_S)
        settled = run_start + sov.OBS_START_SETTLE_S
        if render_rows:
            self.last_render = render_rows[-1]["t"]
        self.facts = {
            "at": now, "role": self.role, "node": self.node,
            "version": read_release_tag(self.release_file), "machine": read_machine(self.identity_file),
            "run_id": os.path.basename(log_path or "") or None,
            "log_age": log_age, "closed": self.closed, "seen_live": self.seen_live, "starting": now < settled,
            "render_age": None if self.last_render is None else now - self.last_render,
            "render": [r for r in render_rows if r["t"] >= max(now - RECENT_S, settled)],
            "inputs": [self._input_facts(n, s, now, settled) for n, s in sorted(self.inputs.items())],
            "watch": self.watch.problems(now, settled, self.newest)}
        if self.switch is not None:
            self.switch.poll(now)
        doc = self.document(now)
        if (doc["state"], doc["health"]) != self.said:  # a change only: the reads themselves are not logged
            self.said = (doc["state"], doc["health"])
            log(f"obs status: state={doc['state']} health={doc['health']} problems={doc['problems']}")

    def document(self, now):
        facts = self.facts  # one read: a pass replaces the dict, it never changes a published one
        state, problems = judge(facts, now)
        if self.switch is not None:
            state, problems = judge_switch(self.switch, facts, now, state, problems)
            failed = self.switch.failed   # issue 1759
            if self.switch.returning:
                state, problems = "on", [("warn", bundle_state_switch.RETURNING)]
            elif failed and now - failed[0] < bundle_state_switch.WAY_BACK_SAID_S:
                problems = [("bad", failed[1]), *problems]
        problems = sorted(problems, key=lambda p: -_RANK[p[0]])  # stable: the worst first
        return {"app": "obs", "version": facts and facts["version"], "run_id": facts and facts["run_id"],
                "health": problems[0][0] if problems else "ok", "problems": [text for _, text in problems],
                "contract": 2, "machine": facts and facts["machine"], "state": state,
                "switchable": self.switch is not None and self.switch.state is not None}


def judge(facts, now):
    """(state, [(health, problem)]) of one published fact dict at NOW. Nothing unread is ever ok."""
    if facts is None:
        return "on", [("warn", "Stav OBS ešte nie je zmeraný")]
    problems = _judge_obs(facts)
    age = now - facts["at"]
    if age > STALE_S:
        problems.insert(0, ("warn", f"Stav OBS je starý {age:.0f} s, meranie na počítači stojí"))
    return ("off" if facts["closed"] else "on"), problems


def judge_switch(switch, facts, now, state, problems):
    """(state, problems) with obs-rig's word added (issue 1561). Facts from before a change say nothing about it."""
    if switch.state is None:
        return state, problems + [("warn", "Vypínač OBS neodpovedá, OBS sa teraz nedá na diaľku vypnúť ani zapnúť")]
    old = facts is None or facts["at"] <= switch.changed_at
    if switch.state == "off":
        # what OBS wrote while it went is no sign that it still runs
        running = (not old and not facts["closed"] and facts["log_age"] is not None and facts["log_age"] <= LOG_SILENT_S
                   and facts["at"] - facts["log_age"] > switch.changed_at + STOP_S)
        return "off", [("bad", "OBS beží, hoci je vypnuté")] if running else []
    if now - switch.changed_at < bundle_state_switch.START_GRACE_S and (old or state == "off"):
        return "on", [("warn", STARTING)]
    if state == "off":  # the log says closed, obs-rig says on: closed by hand, or a start that failed
        return "on", [("bad" if switch.active == "failed" else "warn", "OBS je zapnuté, ale nebeží")]
    return state, problems


def _judge_obs(f):
    if f["log_age"] is None:
        return [("warn", "Záznam OBS chýba alebo sa nedá prečítať, OBS asi nebeží")]
    if f["closed"]:
        return []  # closed on purpose: the contract's "an off service that is fine is ok"
    if f["log_age"] > LOG_SILENT_S:
        if f["seen_live"]:
            return [("bad", f"OBS nebeží alebo zamrzlo: nič nezapísalo už {f['log_age']:.0f} s")]
        return [("warn", "OBS nebeží a naposledy sa nevyplo riadne")]
    if f["starting"]:
        return [("warn", STARTING)]
    return _judge_render(f) + _judge_inputs(f) + f["watch"]


def _judge_render(f):
    if f["render_age"] is None:
        return [("warn", "OBS beží, ale vykresľovanie programu sa nedá prečítať")]
    if f["render_age"] > RENDER_SILENT_S:
        return [("bad", f"OBS beží, ale už {f['render_age']:.0f} s nevykresľuje program")]
    rows = f["render"]
    if not rows or sov.grade_render(rows)["status"] != sov.FAULT:
        return []
    new = rows[-1]
    if new["render_fps"] < RENDER_BROKEN_SHARE * new["target_fps"]:
        return [("bad", _fps_text(new))]
    lagged = sum(r["lagged"] for r in rows)
    slow = min(rows, key=lambda r: r["render_fps"] - r["target_fps"])
    if slow["render_fps"] < slow["target_fps"] - sov.RENDER_FPS_SLACK:
        return [("warn", _fps_text(slow))]
    if lagged:
        return [("warn", f"OBS nestíha obraz programu, zahodené snímky za poslednú minútu: {lagged}")]
    return [("warn", f"OBS nestíha obraz programu: jedna snímka mu trvá {max(r['avg_frame_ms'] for r in rows):g} ms")]


def _fps_text(row):
    return f"OBS nestíha obraz programu: {row['render_fps']:g} z {row['target_fps']:g} snímok za sekundu"


def _judge_inputs(f):
    cams = bundle_state_video.venue_cameras(f["node"])
    judged = [i for i in f["inputs"] if _in_layout(f["node"], i, cams)]
    if not judged:
        if f["role"] == "stream":
            return [("warn", "V OBS sa nenašiel vstup programu zo strihu")]
        if f["role"] == "strih" and cams:
            return [("warn", "V OBS sa nenašli vstupy kamery")]
        return []
    return [p for p in (_judge_input(f["node"], i) for i in judged) if p]


def _in_layout(node, i, cams):
    """False for a camera that is not this venue's (issue 1569), by the input's name or by the camera it takes."""
    if not bundle_state_video.reported(node, i["name"]):
        return False
    camera = i["camera"]
    return cams is None or camera in (0, bundle_state_video.PROGRAM_CAMERA_ID) or f"cam{camera}" in cams


def _judge_input(node, i):
    who, program = _who(node, i)
    if i["age"] > bundle_state_video.QUALITY_MAX_AGE_S:
        return "warn", f"{who}: vstup v OBS prestal hlásiť stav"
    if not i["frames"]:
        if i["delivered"]:
            return "bad", f"{who}: obraz vypadol"
        return "warn", f"{who}: neposiela obraz ({'OBS na strihu je vypnuté' if program else 'je vypnutá'} alebo nevysiela)"
    if i["fps"] < bundle_state_video.QUALITY_MIN_FPS:
        return "warn", f"{who}: len {i['fps']:g} snímok za sekundu"
    if i["lost"]:
        return "warn", f"{who}: poškodený obraz, chyby za poslednú minútu: {i['lost']}"
    return None


def _who(node, i):
    """(the input in the operator's words, is it the strih's program)."""
    cam = bundle_state_video._CAM_INPUT.match(i["name"])
    if cam:
        return f"Kamera {cam.group(1)}", False
    if i["camera"] == bundle_state_video.PROGRAM_CAMERA_ID or i["name"] in sov.PROGRAM_INPUTS:
        return f"Program zo {bundle_state_video.source_of(node, bundle_state_video.PROGRAM_CAMERA_ID)}", True
    return f"Vstup {i['name']}", False
