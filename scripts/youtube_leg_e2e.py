#!/usr/bin/env python3
"""Issue 1404 -- the full-path E2E's BLOCKING YouTube stage (main design 6383793524, Approach 1).

The owner's acceptance point (ROZHODNUTE 5.10.2026) is YouTube's CI test stream "e2e rtmp", read back
as a viewer. The E2E (scripts/recording-e2e.sh, through scripts/lib/youtube-leg.sh) runs:

  start    before StartRecord: a leftover of an earlier run is recovered first, then the
           program-audio channel guard, restreamer's av-gate session (scripts/av_gate_session.py),
           StartStream on the stream OBS (scripts/youtube_leg_obs.py), and the bounded wait until
           the broadcast is live. Any refusal stops what was started.
  watch    in the background while live: the channel guard every --poll s (anything but a clean
           reading stops the stream + the session at once), the recording's start time, and a
           harness that died without its cleanup.
  stop     after the stream StopRecord, in cleanup(), and from the watch: StopStream + the session
           stop; idempotent, under a lock (--stream-only: the quick half cleanup() runs first).
  recover  a broadcast a cancelled run left live: the dev1 marker (--marker) names it; its stream is
           stopped only when the stream's own age proves it is ours, its session when the ssh
           password is there. Called by rig-busy-gate.sh (a stream we left would block the next
           run there) and by `start`. Always exit 0; it prints what it did.
  prefetch right after the stop, in the background (design 6387919956 parts b + c): the stream
           recording goes from the stream box straight to the MEASUREMENT HOST (dev2,
           scripts/youtube_leg_host.py) and its tick map is decoded there (`--prime-ticks`), while
           the E2E merges and YouTube processes the VOD. The outcome lands in the state.
  measure  after the merge: the VOD wait, the windows (the switch schedule, trimmed), the YouTube-leg
           verdict tool (scripts/youtube_leg_verdict.py) ON THE MEASUREMENT HOST against the stream
           recording (it finds the early tick map in its cache; a pull or a decode the prefetch did
           not finish is done again here, once), the verdict JSON + tick maps back to dev1, the
           host's stage dir deleted, and the fold of a `youtube_leg` block into the run's verdict JSON
           (a crash folds UNKNOWN). A measurement host that cannot be reached is UNKNOWN by name,
           never a measurement on dev1.
  purge    cleanup(): stop a prefetch still running and delete the host's stage dir (idempotent).

Every outcome other than a verdict PASS blocks the run (a refused delivery, a guard refusal, no VOD,
a tool UNKNOWN, a window left unmeasured): never a skip. State: <dir>/state.json (+ state.lock).
Exit 0 = OK / PASS, 1 = the stage failed (the reason is in the state and the block).

Issue 1387 (REPORT-ONLY, `start --tap-inpoint`): right after StartStream the stage also records what
restreamer RECEIVES (scripts/youtube_leg_tap.py: an ffmpeg copy of restreamer's local inpoint on the
stream box, idle priority, off the OBS cores); `stop` ends it, and `measure` judges it after the VOD
with the same tool and windows (the block's `points`, scripts/youtube_leg_points.py), so the A/V step
the VOD shows can be placed before or after restreamer. It never changes the verdict.

Test seams (an executable taking the same arguments): YOUTUBE_LEG_SESSION_CMD, YOUTUBE_LEG_OBS_CMD,
YOUTUBE_LEG_GUARD_CMD, YOUTUBE_LEG_TAP_CMD, YOUTUBE_LEG_SSH_CMD (ssh to the measurement host);
YOUTUBE_LEG_MARKER (the dev1 marker path).
"""
import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import youtube_leg_host as ylh  # noqa: E402
import youtube_leg_points as ylp  # noqa: E402
import youtube_leg_tiles as ylt  # noqa: E402
from youtube_leg_proc import install_cleanup, run_bounded  # noqa: E402

SCHEMA = 1
BLOCK_KEY = "youtube_leg"
WINDOW_HEAD_S = 3.0   # skip the start of each segment (the cut + the genlock settle)
WINDOW_TAIL_S = 2.0   # end before the next cut / the StopStream (the tool wants >= 1 s)
WINDOW_MIN_S = 10.0
GUARD_TIMEOUT_S, STEP_TIMEOUT_S = 20, 90
# issue 1387, the restreamer-input capture (report-only). The stop's bound keeps a whole `stop` (StopStream
# 90 + the session stop 90 + this) under the lib's `timeout 240`.
# The start runs while the broadcast is already live and before the lib spawns the channel guard watch, so
# both of its calls are short: at most ~45 s without the guard (a few s normally).
TAP_SERVICE_TIMEOUT_S, TAP_START_TIMEOUT_S, TAP_STOP_TIMEOUT_S = 15, 30, 45
POINT_MIN_S = 300          # less time than this left in the measure budget: the point is not started
POINT_SLACK_S = 120        # the point's fetch-back + the host cleanup after its bound
OURS_TOLERANCE_S = 120.0  # a leftover stream is ours when its own start is this close to our publish
BUSY_WAIT_S = 300.0       # restreamer keeps the slot while it tears our recovered session down
DEFAULT_MARKER = os.path.join(os.path.expanduser("~"), ".camera-box", "youtube-leg-live.json")
PREFETCH_POLL_S = 2.0
FOREIGN_REASON = ("non-measurement audio on the stream program -- the YouTube broadcast was stopped at "
                  "once to protect the channel")


def _cmd(env_name, script):
    override = os.environ.get(env_name)
    return [override] if override else [sys.executable, os.path.join(_HERE, script)]


def run_json(cmd, timeout):
    """(rc, decoded last JSON line | {}, text) of a step, its whole process group bounded; a
    timeout or a launch error = rc 2 with a reason."""
    try:
        r = run_bounded(cmd, timeout, text=True)
    except subprocess.TimeoutExpired:
        name = os.path.basename(cmd[1] if len(cmd) > 1 else cmd[0])
        return 2, {"reason": f"{name} timed out after {timeout} s"}, ""
    except OSError as e:
        return 2, {"reason": f"cannot run {cmd[0]}: {e}"}, ""
    data = {}
    for line in reversed((r.stdout or "").strip().splitlines()):
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    if not isinstance(data, dict):
        data = {}
    if r.returncode != 0 and not data.get("reason"):
        data["reason"] = ((r.stderr or "") or (r.stdout or "")).strip()[-300:] or f"exit {r.returncode}"
    return r.returncode, data, (r.stdout or "") + (r.stderr or "")


# ------------------------------------------------------------------ state + marker

class Stage:
    def __init__(self, d):
        self.dir = d
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, "state.json")

    def read(self):
        try:
            with open(self.path) as f:
                st = json.load(f)
            return st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            return {}

    def write(self, st):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, self.path)

    @contextlib.contextmanager
    def locked(self):
        with open(os.path.join(self.dir, "state.lock"), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            st = self.read()
            yield st
            self.write(st)


def _note(st, text):
    st.setdefault("events", []).append(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {text}")
    print(f"    [youtube-leg] {text}", flush=True)


def _fail(st, reason):
    if not st.get("failure"):
        st["failure"] = reason
    st["phase"] = "failed"
    _note(st, f"FAILED: {reason}")


def _set(stage, note=None, failure=None, **kv):
    """One short locked update (never held across a slow step: a stop from cleanup() or the watch
    must always get the lock within seconds)."""
    with stage.locked() as st:
        st.update(kv)
        if note:
            _note(st, note)
        if failure:
            _fail(st, failure)
        return dict(st)


def marker_write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def marker_read(path):
    try:
        with open(path) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


def marker_clear(path, session_id):
    """Remove the marker only when it still names this stage's session (a later run's is kept)."""
    m = marker_read(path)
    if m is not None and m.get("session_id") == session_id:
        with contextlib.suppress(OSError):
            os.remove(path)


# ------------------------------------------------------------------ the steps

class Ctx:
    def __init__(self, a):
        self.a = a
        self.session = _cmd("YOUTUBE_LEG_SESSION_CMD", "av_gate_session.py") + [
            "--host", a.host, "--user", a.user]
        self.obs = _cmd("YOUTUBE_LEG_OBS_CMD", "youtube_leg_obs.py") + ["--host", a.host]
        self.guard = _cmd("YOUTUBE_LEG_GUARD_CMD", "program_audio_guard.py")
        self.marker = a.marker or os.environ.get("YOUTUBE_LEG_MARKER") or DEFAULT_MARKER
        self.tap = _cmd("YOUTUBE_LEG_TAP_CMD", "youtube_leg_tap.py") + [
            "--host", a.host, "--user", a.user, "--key", ylh.stage_key(a.dir)[:64]]

    def measure_host(self, stage):
        return ylh.Host(self.a.measure_host, ylh.stage_key(stage.dir), self.a.measure_workers)

    def guard_ok(self):
        rc, _, text = run_json(self.guard, GUARD_TIMEOUT_S)
        return rc == 0, " ".join(text.split())[:300]


def do_stop(ctx, stage, why, stream_only=False, record_stopped=False):
    """StopStream + the session stop, each once; True when both are done (or never began). The full stop
    then ends the restreamer-input capture, outside the stage lock (the guard watch and cleanup() keep
    getting the lock within seconds)."""
    ok = _stop_stream_and_session(ctx, stage, why, stream_only, record_stopped)
    if not stream_only:
        _tap_stop(ctx, stage, why)
    return ok


def _stop_stream_and_session(ctx, stage, why, stream_only, record_stopped):
    with stage.locked() as st:
        if record_stopped:
            st.setdefault("record_stop_utc", time.time())
        ok = True
        if st.get("stream_started") and not st.get("stream_stopped"):
            rc, d, _ = run_json(ctx.obs + ["stream-stop"], STEP_TIMEOUT_S)
            if rc == 0:
                st["stream_stopped"] = True
                st["unpublish_utc"] = d.get("unpublish_utc")
                _note(st, f"StopStream done ({why})")
            else:
                ok = False
                _note(st, f"StopStream FAILED ({why}): {d.get('reason')}")
        if stream_only:
            return ok
        if st.get("session_id") and not st.get("session_stopped"):
            rc, d, _ = run_json(ctx.session + ["stop", "--id", st["session_id"]], STEP_TIMEOUT_S)
            if rc == 0:
                st["session_stopped"] = True
                _note(st, f"restreamer session {st['session_id']} stop requested ({why})")
            else:
                ok = False
                _note(st, f"restreamer session stop FAILED ({why}): {d.get('reason')}")
        if ok and st.get("phase") in ("starting", "live"):
            st["phase"] = "stopped"
        if ok and st.get("session_id"):
            marker_clear(ctx.marker, st["session_id"])
        return ok


def _tap_start(ctx, stage):
    """Issue 1387 (report-only): record what restreamer receives, from right after StartStream. A
    failure is recorded on the state, never fails the stage."""
    rc, d, _ = run_json(ctx.obs + ["stream-service"], TAP_SERVICE_TIMEOUT_S)
    if rc != 0 or not d.get("url"):
        tap = {"started": False, "reason": f"no restreamer inpoint URL: {d.get('reason')}"}
    else:
        rc, d, _ = run_json(ctx.tap + ["start", "--url", d["url"]], TAP_START_TIMEOUT_S)
        # attempted: a start that ran over its bound may still have left a capture on the box (purge-tap)
        tap = ({k: v for k, v in d.items() if k != "ok"} if rc == 0 and d.get("started")
               else {"started": False, "attempted": True, "reason": d.get("reason")})
    note = (f"the restreamer-input capture runs on {tap.get('cpus')} ({tap.get('priority')})" if tap.get("started")
            else f"no restreamer-input capture (report-only point): {tap.get('reason')}")
    _set(stage, note, tap=tap)


def _tap_stop(ctx, stage, why):
    """End the restreamer-input capture once (it ends by itself when the publisher stops). The remote stop
    runs without the stage lock; a second stop meanwhile is harmless (the capture is already gone)."""
    tap = stage.read().get("tap") or {}
    if not tap.get("started") or tap.get("stopped"):
        return
    rc, d, _ = run_json(ctx.tap + ["stop"], TAP_STOP_TIMEOUT_S)
    with stage.locked() as st:
        tap = st.get("tap") or {}
        if tap.get("stopped"):
            return
        if rc == 0:
            tap.update(stopped=True, how=d.get("how"), bytes=d.get("bytes"), path=d.get("path") or tap.get("path"),
                       ffmpeg_log=d.get("ffmpeg_log"))
            _note(st, f"the restreamer-input capture ended ({d.get('how')}, {d.get('bytes')} bytes; {why})")
        else:
            tap["stop_reason"] = d.get("reason")
            _note(st, f"the restreamer-input capture stop FAILED ({why}): {d.get('reason')}")
        st["tap"] = tap


def _tap_purge(ctx, stage):
    """Delete the capture on the stream box once (after the measurement host has it, or in cleanup())."""
    tap = stage.read().get("tap") or {}
    if not (tap.get("started") or tap.get("attempted")) or tap.get("purged"):
        return
    rc, d, _ = run_json(ctx.tap + ["purge"], STEP_TIMEOUT_S)
    with stage.locked() as st:
        t = st.get("tap") or {}
        if rc == 0:
            t["purged"] = True
            _note(st, "the restreamer-input capture is deleted on the stream box")
        else:
            _note(st, f"the restreamer-input capture could NOT be deleted on the stream box: {d.get('reason')}")
        st["tap"] = t


def do_recover(ctx, with_session):
    """Stop what a cancelled earlier run left live (the marker names it); returns the recovered
    session id (so a 409 busy on that holder can be waited out) or None. Never raises."""
    m = marker_read(ctx.marker)
    if not m:
        return None
    sid, publish = m.get("session_id"), m.get("publish_utc")
    print(f"    [youtube-leg] recover: a previous run left the YouTube stage marked live (session {sid})", flush=True)
    stream_done = True
    rc, d, _ = run_json(ctx.obs + ["stream-status"], STEP_TIMEOUT_S)
    if rc != 0:
        stream_done = False
        print(f"    [youtube-leg] recover: stream status unreadable, kept the marker: {d.get('reason')}", flush=True)
    elif d.get("active"):
        since = d.get("since_utc")
        if isinstance(publish, (int, float)) and isinstance(since, (int, float)) \
                and abs(since - publish) <= OURS_TOLERANCE_S:
            rc, d2, _ = run_json(ctx.obs + ["stream-stop"], STEP_TIMEOUT_S)
            stream_done = rc == 0
            print("    [youtube-leg] recover: " + ("StopStream of OUR leftover stream done" if stream_done else
                  f"StopStream of our leftover stream FAILED: {d2.get('reason')}"), flush=True)
        else:
            print(f"    [youtube-leg] recover: the stream box streams, but it is NOT our leftover (started "
                  f"{since}, ours published {publish}): never touched", flush=True)
    session_done = not sid
    if sid and with_session:
        rc, d, _ = run_json(ctx.session + ["stop", "--id", sid], STEP_TIMEOUT_S)
        session_done = rc == 0
        print(f"    [youtube-leg] recover: session {sid} stop " + ("requested" if session_done else
              f"FAILED: {d.get('reason')}"), flush=True)
    if stream_done and session_done:
        with contextlib.suppress(OSError):
            os.remove(ctx.marker)
    return sid


def _session_start(ctx, recovered):
    a = ctx.a
    args = ctx.session + ["start", "--requester", a.requester, "--title", a.title]
    end = time.monotonic() + (BUSY_WAIT_S if recovered else 0)
    while True:
        rc, d, _ = run_json(args, STEP_TIMEOUT_S)
        if rc == 0 and d.get("session_id"):
            return rc, d
        if recovered and d.get("holder_session_id") == recovered and time.monotonic() < end:
            print(f"    [youtube-leg] restreamer still tears down the recovered session {recovered}, waiting", flush=True)
            time.sleep(a.busy_poll)
            continue
        return rc, d


def do_start(ctx, stage):
    a = ctx.a
    with stage.locked() as st:
        st.clear()
        st.update({"schema": SCHEMA, "phase": "starting", "host": a.host})
    recovered = do_recover(ctx, with_session=True)
    clean, line = ctx.guard_ok()
    if not clean:
        _set(stage, failure=f"the program-audio channel guard refused before the broadcast: {line}")
        return 1
    rc, d = _session_start(ctx, recovered)
    if rc != 0 or not d.get("session_id"):
        _set(stage, failure=f"restreamer delivery refused: {d.get('reason')}")
        return 1
    sid = d["session_id"]
    _set(stage, f"restreamer session {sid} (broadcast {d.get('broadcast_id')}) starting",
         session_id=sid, broadcast_id=d.get("broadcast_id"))
    # a provisional publish time: a cancel inside StartStream still leaves recover a time to prove
    # the stream ours by (the real start lands within the request's bound, inside OURS_TOLERANCE_S)
    marker_write(ctx.marker, {"session_id": sid, "host": a.host, "dir": stage.dir, "publish_utc": time.time()})
    # stream_started is set BEFORE the request: a StartStream whose answer is lost must still be stopped
    if _set(stage, stream_started=True).get("phase") != "starting":  # cleanup() stopped the stage meanwhile
        return 1
    rc, d, _ = run_json(ctx.obs + ["stream-start"], STEP_TIMEOUT_S)
    if rc != 0:
        # a stream that was already running is not ours: never stop it
        _set(stage, failure=f"StartStream on the stream OBS failed: {d.get('reason')}",
             stream_started=not d.get("foreign"))
    else:
        marker_write(ctx.marker, {"session_id": sid, "host": a.host, "dir": stage.dir,
                                  "publish_utc": d.get("publish_utc")})
        st = _set(stage, "StartStream done, waiting for the broadcast to go live", publish_utc=d.get("publish_utc"))
        if st.get("phase") != "starting":  # a stop raced the StartStream: stop the output we just started
            rc2, d2, _ = run_json(ctx.obs + ["stream-stop"], STEP_TIMEOUT_S)
            _set(stage, "StopStream after a stop raced the StartStream: " + ("done" if rc2 == 0 else
                 f"FAILED: {d2.get('reason')}"), stream_stopped=rc2 == 0)
            return 1
        rc, d, _ = run_json(ctx.session + ["wait-ready", "--id", sid, "--deadline", str(a.ready_deadline)],
                            a.ready_deadline + 120)
        if rc != 0:
            _set(stage, failure=f"the YouTube broadcast never went live: {d.get('reason')}")
        else:
            with stage.locked() as st:
                if st.get("phase") != "starting":  # a stop (cleanup) or the guard came first
                    return 1
                st["phase"] = "live"
                _note(st, "the YouTube broadcast is LIVE")
            if a.tap_inpoint:  # restreamer's input carries our media now; StartRecord comes after this
                _tap_start(ctx, stage)
            return 0
    do_stop(ctx, stage, "the start failed")
    return 1


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie answers kill -0: read its state
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _run_fault(ctx, stage, ingest):
    """Issue 1624: cut one live ingest once, on purpose. A failed cut is recorded, never retried."""
    rc, d, _ = run_json(ctx.session + ["fault", "--id", stage.read().get("session_id") or "", "--ingest", ingest],
                        STEP_TIMEOUT_S)
    ok = rc == 0 and d.get("unix_ms") is not None
    row = {"ingest": ingest, "ok": ok, "utc": d["unix_ms"] / 1000.0 if ok else time.time(),
           "last_pushed_chunk_id": d.get("last_pushed_chunk_id"), "reason": None if ok else str(d.get("reason"))}
    with stage.locked() as st:
        st.setdefault("faults", []).append(row)
        _note(st, f"the {ingest} YouTube ingest was cut on purpose" if ok else
              f"the {ingest} YouTube ingest could NOT be cut: {row['reason']}")


def do_watch(ctx, stage):
    a = ctx.a
    plan = ylt.parse_plan(a.faults)
    if plan:
        _set(stage, faults_planned=[i for i, _ in plan])
    for _ in range(int(a.max_s / max(a.poll, 0.05)) + 1):
        st = stage.read()
        if st.get("phase") != "live":
            return 0
        if not _alive(a.parent):
            with stage.locked() as st:
                _note(st, "the E2E harness is gone without its cleanup")
            do_stop(ctx, stage, "the harness died")
            return 0
        clean, line = ctx.guard_ok()
        if not clean:
            with stage.locked() as st:
                if st.get("phase") == "live":
                    _fail(st, f"{FOREIGN_REASON}: {line}")
            do_stop(ctx, stage, "the channel guard refused")
            return 0
        if st.get("record_start_utc") is None:
            rc, d, _ = run_json(ctx.obs + ["record-start"], STEP_TIMEOUT_S)
            if rc == 0 and d.get("record_start_utc") is not None:
                with stage.locked() as st:
                    st.setdefault("record_start_utc", d["record_start_utc"])
                    _note(st, "the stream recording start read from OBS")
        else:
            ingest = ylt.due(plan, st.get("faults"), st["record_start_utc"], time.time())
            if ingest:
                _run_fault(ctx, stage, ingest)
        time.sleep(a.poll)
    return 0


# ------------------------------------------------------------------ measure + fold

def windows_from_schedule(schedule, head_s=WINDOW_HEAD_S, tail_s=WINDOW_TAIL_S, min_s=WINDOW_MIN_S):
    """[(name, start_s, end_s)] from the switch schedule's [{cambox, start_ns, end_ns}], each
    segment trimmed; a segment shorter than min_s after the trim is left out (and named)."""
    out, dropped = [], []
    for i, w in enumerate(schedule or []):
        a = int(w["start_ns"]) / 1e9 + head_s
        b = int(w["end_ns"]) / 1e9 - tail_s
        name = f"w{i + 1:02d}-{w.get('cambox', '?')}"
        (out if b - a >= min_s else dropped).append((name, a, b))
    return out, [d[0] for d in dropped]


def window_args(windows):
    return [f"{n}:{a:.3f}:{b:.3f}" for n, a, b in windows]


def summarize(result):
    """The block's per-window digest of the tool's youtube-leg-verdict.json."""
    rows = []
    for w in result.get("windows") or []:
        ds, au, av = w.get("dupskip") or {}, w.get("audio") or {}, w.get("av") or {}
        rows.append({"name": w.get("name"), "errors": w.get("errors") or [],
                     "dup": ds.get("dup"), "skip": ds.get("skip"),
                     "audio_lag_jumps": au.get("lag_jumps"), "audio_lag_jump_details": ylp.lag_jump_details(au),
                     "audio_low_corr": au.get("low_corr"),
                     "audio_silent": au.get("silent"), "av_delta_ms": av.get("delta_ms"),
                     "av_vod_ms": av.get("vod_ms"), "av_rec_ms": av.get("rec_ms")})
    return rows


def make_block(verdict, reasons, st, result=None, tool_exit=None, windows=None, dropped=None):
    return {"schema": SCHEMA, "verdict": verdict, "pass": verdict == "PASS", "gates_overall_pass": True,
            "end_point": "YouTube VOD (e2e rtmp)", "reasons": reasons,
            "session_id": st.get("session_id"), "broadcast_id": st.get("broadcast_id"),
            "vod_id": st.get("vod_id"), "publish_utc": st.get("publish_utc"),
            "unpublish_utc": st.get("unpublish_utc"), "record_start_utc": st.get("record_start_utc"),
            "tool_exit": tool_exit, "windows_measured": len(windows or []), "windows_dropped": dropped or [],
            "windows": summarize(result or {}),
            "faults": (result or {}).get("faults") or [], "tiles_judged": len((result or {}).get("tiles") or []), "criteria": ((result or {}).get("criteria") or {}).get("status"),
            "measure_host": st.get("measure_host"), "early": st.get("prefetch"), "events": st.get("events", [])}


def fold(verdict_json, block):
    """Put the block into the run's verdict JSON (when it exists); the merge's own overall_pass is
    left as it is, like the program-audio block: the E2E folds the stage into its exit."""
    if not verdict_json or not os.path.isfile(verdict_json):
        return False
    with open(verdict_json) as f:
        v = json.load(f)
    v[BLOCK_KEY] = block
    tmp = verdict_json + ".tmp"
    with open(tmp, "w") as f:
        json.dump(v, f, indent=1)
    os.replace(tmp, verdict_json)
    return True


def _verdict_args(a, st, windows, host, rec, vod=None, out="verdict", tiles=()):
    """The verdict tool's arguments on the measurement host (its paths in the host's stage dir); `vod`
    + `out` judge another point (a file on the host) the same way (issue 1387)."""
    # one argv word (issue 1511): a YouTube id may start with '-', which argparse reads as an option after
    # a separate `--vod`
    args = [f"--vod={vod or st['vod_id']}", "--recording", f"{rec}@{st['record_start_utc']:.3f}",
            "--markers", host.path("in", "markers.csv"), "--out", host.path(out),
            "--probe-bin", host.path("in", "recording-verdict")]
    for w in window_args(windows):
        args += ["--windows", w]
    for t in window_args(tiles):
        args += ["--tiles", t]
    if tiles:
        for f in st.get("faults") or []:
            if f.get("ok"):
                args += ["--faults", f"{f['ingest']}:{f['utc']:.3f}"]
    if st.get("publish_utc") is not None:
        args += ["--publish", f"{st['publish_utc']:.3f}"]
    if st.get("unpublish_utc") is not None:
        args += ["--unpublish", f"{st['unpublish_utc']:.3f}"]
    return args


def recording_name(stream_path):
    """The stream recording's file name on the measurement host (its extension kept)."""
    base = os.path.basename(stream_path or "")
    ext = base.rsplit(".", 1)[1] if "." in base else "mkv"
    return "stream-recording." + ("".join(c for c in ext if c.isalnum()) or "mkv")


def prefetch_bound(decode_timeout):
    """How long a prefetch can take by its own bounds (check, sweep, code, pull, early decode)."""
    return (ylh.CHECK_TIMEOUT_S + 2 * ylh.STAGE_TIMEOUT_S + ylh.PULL_TIMEOUT_S + decode_timeout
            + 3 * ylh.LOCAL_SLACK_S)


def windows_stream_box_reason(a):
    """Why the stream box cannot be pulled from, or None: the host pulls over scp from a Linux
    stream box only (scripts/lib/stream-box.sh's class; a Windows box needs win_ssh_download)."""
    if a.stream_platform == "linux":
        return None
    return (f"the stream box {a.host} is a {a.stream_platform.capitalize()}-class box: the measurement host "
            "pulls the recording over scp from a Linux stream box only")


def do_prefetch(ctx, stage):
    """Pull the stream recording to the measurement host and decode its tick map there, now (it
    overlaps the merge and the VOD wait). Every outcome lands in the state; never raises. Removes its
    own prefetch.pid when it ends (a later reader never meets a stale pid)."""
    try:
        return _prefetch(ctx, stage)
    finally:
        with contextlib.suppress(OSError):
            if _read_pid(stage) == os.getpid():
                os.remove(os.path.join(stage.dir, "prefetch.pid"))


def _prefetch(ctx, stage):
    a = ctx.a
    st = stage.read()
    if st.get("phase") == "failed" or st.get("record_start_utc") is None:
        return 0  # nothing will be measured: the measure step names why
    host = ctx.measure_host(stage)
    name = recording_name(a.stream_path)
    info = {"host": host.host, "recording": name}
    refused = windows_stream_box_reason(a)
    if refused:
        _set(stage, f"no early measurement: {refused}", prefetch=dict(info, reason=refused))
        return 0
    _set(stage, f"the stream recording goes to the measurement host {host.host} and is decoded there now",
         prefetch=dict(info), measure_host=host.host)
    try:
        host.check()
        host.stage_code()
        t0 = time.monotonic()
        host.pull(a.user, os.environ.get("AV_GATE_SSH_PASSWORD", ""), a.host, a.stream_path, name)
        info.update(pulled=True, pull_s=round(time.monotonic() - t0, 1))
        _set(stage, f"the stream recording is on {host.host} ({info['pull_s']} s); its early decode starts",
             prefetch=dict(info))
        t0 = time.monotonic()
        rc, out = host.prime(host.path(name), a.decode_timeout)
        elapsed = time.monotonic() - t0
        info.update(decode_rc=rc, decode_s=round(elapsed, 1))
        if rc != 0:
            info["reason"] = (stopped_reason("the early decode", rc, elapsed, a.decode_timeout)
                              or " ".join(out.split())[-300:] or f"exit {rc}")
    except ylh.HostError as e:
        info.update(reason=str(e), unreachable=e.unreachable)
    note = (f"the early decode on {host.host} finished in {info.get('decode_s')} s" if info.get("decode_rc") == 0
            else f"the early measurement did not finish: {info.get('reason')}")
    _set(stage, note, prefetch=dict(info))
    return 0


def stopped_reason(what, rc, elapsed, bound):
    """The reason of a remote step `timeout` stopped (124, or 137 at the bound) or something else
    killed (137 inside the bound: the OOM killer on a loaded host), else None."""
    if rc == 124 or (rc == 137 and elapsed >= bound):
        return f"{what} ran over {bound:.0f} s"
    if rc == 137:
        return f"{what} was killed (exit 137) after {elapsed:.0f} s, inside its {bound:.0f} s bound"
    return None


def _read_pid(stage):
    try:
        with open(os.path.join(stage.dir, "prefetch.pid")) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _prefetch_pid(stage):
    """The pid of THIS stage's prefetch while it runs, else None: a pid file left behind can name a
    reused pid (an unrelated process), so the process must be this tool's prefetch of this stage dir."""
    pid = _read_pid(stage)
    if pid is None:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = f.read().split(b"\0")
    except OSError:
        return None
    me = os.path.basename(sys.argv[0] or __file__).encode()  # the same script (also under the lib's override)
    ours = (any(os.path.basename(x) == me for x in argv) and b"prefetch" in argv
            and os.path.abspath(stage.dir).encode() in [os.path.abspath(x.decode("utf-8", "replace")).encode()
                                                       for x in argv if x])
    return pid if ours else None


def _end_prefetch(stage, why):
    """Stop a prefetch that still runs (its own cleanup kills its ssh steps); True if it did."""
    pid = _prefetch_pid(stage)
    if pid is None or not _alive(pid):
        return False
    with contextlib.suppress(OSError):
        os.kill(pid, 15)
    _set(stage, f"the prefetch was still running and was stopped ({why})")
    return True


def _await_prefetch(ctx, stage):
    """Wait (bounded by the prefetch's own bounds) for a prefetch still pulling or decoding."""
    pid = _prefetch_pid(stage)
    if pid is None or not _alive(pid):
        return
    _set(stage, "waiting for the early decode on the measurement host")
    end = time.monotonic() + prefetch_bound(ctx.a.decode_timeout)
    while _alive(pid) and time.monotonic() < end:
        time.sleep(PREFETCH_POLL_S)
    _end_prefetch(stage, "it ran past its own bounds")


def _await_pull(stage):
    """Wait until the prefetch has the recording on the measurement host (its decode needs no rig)."""
    pid = _prefetch_pid(stage)
    end = time.monotonic() + ylh.PULL_TIMEOUT_S + 120
    while (pid is not None and _alive(pid) and time.monotonic() < end
           and not (stage.read().get("prefetch") or {}).get("pulled")):
        time.sleep(PREFETCH_POLL_S)


def _measure_on_host(ctx, stage, host, windows, dropped):
    """The verdict tool on the measurement host: (verdict, reasons, result, tool_exit, windows, dropped)."""
    a = ctx.a
    _await_prefetch(ctx, stage)
    host.check()
    host.stage_code()
    name = recording_name(a.stream_path)
    pre = stage.read().get("prefetch") or {}
    if not (pre.get("pulled") and host.has(name)):
        if stage.read().get("handed_over"):  # issue 1580: the stream box may belong to another holder now
            raise ylh.HostError("the recording is gone from the measurement host after the rig was handed back")
        _set(stage, f"the early pull did not deliver the recording ({pre.get('reason') or 'it never ran'}): "
                    "pulling it now (the one retry)")
        host.pull(a.user, os.environ.get("AV_GATE_SSH_PASSWORD", ""), a.host, a.stream_path, name)
        pre = dict(pre, retried_pull=True)
    if pre.get("decode_rc") != 0:
        _set(stage, f"the early decode did not finish ({pre.get('reason') or 'it never ran'}): the verdict run "
                    "decodes the recording again (the one retry)")
        pre = dict(pre, retried_decode=True)
    _set(stage, prefetch=pre)
    host.put_inputs(a.markers, a.probe_bin)
    st = stage.read()
    t0 = time.monotonic()
    rc, out = host.run_tool(_verdict_args(a, st, windows, host, host.path(name), tiles=_tiles(a)), a.tool_timeout)
    stopped = stopped_reason("the YouTube-leg verdict tool", rc, time.monotonic() - t0, a.tool_timeout)
    print(out[-3000:], flush=True)
    if stopped:
        # what the run finished (the tick maps, their read counters) still comes back for the diagnosis
        try:
            got = host.fetch(os.path.join(a.dir, "verdict"))
            _set(stage, f"from {host.host} after the bound ran out: {', '.join(got) or 'nothing'}")
        except ylh.HostError as e:
            _set(stage, f"nothing came back after the bound ran out: {e}")
        return "UNKNOWN", [stopped], None, None, windows, dropped
    got = host.fetch(os.path.join(a.dir, "verdict"))
    _set(stage, f"from {host.host}: {', '.join(got) or 'nothing'}", tool_ran=True)
    return _read_result(a, rc, windows, dropped, st)


def _read_result(a, tool_exit, windows, dropped, st):
    path = os.path.join(a.dir, "verdict", "youtube-leg-verdict.json")
    try:
        with open(path) as f:
            result = json.load(f)
    except (OSError, ValueError) as e:
        return "UNKNOWN", [f"the verdict tool wrote no verdict (exit {tool_exit}): {e}"], None, tool_exit, windows, dropped
    overall = result.get("overall")
    verdict = overall if overall in ("PASS", "FAIL") and tool_exit == {"PASS": 0, "FAIL": 1}[overall] else "UNKNOWN"
    reasons = list(result.get("reasons") or [])
    if verdict == "UNKNOWN" and not reasons:
        reasons = [f"the verdict tool said {overall!r} with exit {tool_exit}"]
    if dropped and verdict == "PASS":
        verdict = "UNKNOWN"  # a part of the recording was never judged on YouTube
    unproven = ylt.plan_problems(st.get("faults_planned"), st.get("faults"))
    if unproven:  # issue 1624: a run without its ingest deaths does not prove that YouTube survives one
        reasons += unproven
        verdict = "UNKNOWN" if verdict == "PASS" else verdict
    return verdict, reasons, result, tool_exit, windows, dropped


def _schedule(a):
    if a.schedule and os.path.isfile(a.schedule):
        with open(a.schedule) as f:
            return json.load(f)
    return []


def _tiles(a):
    return ylt.tiles_from_schedule(_schedule(a))


def _windows(a, st):
    schedule = _schedule(a)
    if schedule:
        return windows_from_schedule(schedule)
    # no sweep: the one steady-state window inside the recording
    end = st.get("record_stop_utc") or st.get("unpublish_utc")
    return [("w01-steady", st["record_start_utc"] + 5.0, end - 3.0)], []


def _await_vod(ctx, stage):
    """Wait for the processed VOD (asks restreamer on the stream box) once; None, or why there is none."""
    st = stage.read()
    if st.get("vod_id"):
        return None
    a = ctx.a
    rc, d, _ = run_json(ctx.session + ["wait-done", "--id", st["session_id"], "--deadline", str(a.done_deadline)],
                        a.done_deadline + 120)
    if rc != 0 or not d.get("vod_id"):
        return f"no YouTube VOD: {d.get('reason')}"
    with stage.locked() as st:
        st["vod_id"] = d["vod_id"]
        _note(st, f"the YouTube VOD {d['vod_id']} is processed")
    return None


def _handover(ctx, stage):
    """Everything the measurement still needs from the stream box, brought to the measurement host: the
    recording (the prefetch), the VOD's id, the restreamer-input capture. None, or why the rig is kept."""
    a, st = ctx.a, stage.read()
    if st.get("phase") == "failed" or not (st.get("stream_stopped") and st.get("session_stopped")):
        return "the YouTube stage did not end cleanly"
    if not a.stream_path or windows_stream_box_reason(a):
        return windows_stream_box_reason(a) or "the stream recording's path is unknown"
    _await_pull(stage)
    if not (stage.read().get("prefetch") or {}).get("pulled"):
        return "the stream recording is not on the measurement host"
    no_vod = _await_vod(ctx, stage)
    if no_vod:
        return no_vod
    host = ctx.measure_host(stage)
    host.check()
    if not host.has(recording_name(a.stream_path)):
        return "the stream recording is not on the measurement host"
    if not ylp.input_skip_reason(stage.read().get("tap"), True):
        try:
            host.pull(a.user, os.environ.get("AV_GATE_SSH_PASSWORD", ""), a.host, stage.read()["tap"]["path"],
                      ylp.CAPTURE_NAME)
            _set(stage, "the restreamer-input capture is on the measurement host", capture_on_host=True)
        except ylh.HostError as e:  # a report-only point: it never keeps the rig
            _set(stage, f"the restreamer-input capture did not reach the measurement host: {e}")
    _tap_purge(ctx, stage)
    return None


def do_handover(ctx, stage):
    """Issue 1580: rc 0 = nothing on the rig is needed any more, the measurement runs without the lease."""
    _set(stage, handover_t0=time.monotonic())  # the measure budget counts from here (one clock per boot)
    try:
        why = _handover(ctx, stage)
    except Exception as e:  # noqa: BLE001 -- the rig is kept and the gate measures as before
        traceback.print_exc()
        why = f"{type(e).__name__}: {e}"
    _set(stage, f"the rig is kept during the measurement: {why}" if why else
         "the measurement needs nothing from the rig any more", handed_over=not why)
    return 1 if why else 0


def _measure(ctx, stage):
    """(verdict, reasons, result, tool_exit, windows, dropped)."""
    a = ctx.a
    st = stage.read()
    if not st:
        return "UNKNOWN", ["the YouTube stage never started (no stage state)"], None, None, [], []
    if st.get("phase") == "failed":
        return "UNKNOWN", [st.get("failure") or "the stage failed"], None, None, [], []
    if not (st.get("stream_stopped") and st.get("session_stopped")):
        return "UNKNOWN", ["the broadcast was never stopped cleanly, the VOD has no defined end"], None, None, [], []
    if st.get("record_start_utc") is None:
        return "UNKNOWN", ["the stream recording's start time was never read from OBS"], None, None, [], []
    if not a.stream_path:
        return "UNKNOWN", ["the stream recording's path on the stream box is unknown (its StopRecord returned none)"], \
            None, None, [], []
    if windows_stream_box_reason(a):
        return "UNKNOWN", [windows_stream_box_reason(a)], None, None, [], []
    if not a.markers or not os.path.isfile(a.markers):
        return "UNKNOWN", [f"the cam2 marker log is missing ({a.markers or 'no path'})"], None, None, [], []
    if not os.path.isfile(a.probe_bin):
        return "UNKNOWN", [f"the recording-verdict probe binary is missing on dev1 ({a.probe_bin})"], None, None, [], []
    windows, dropped = _windows(a, st)
    if not windows:
        return "UNKNOWN", ["no measurable window"], None, None, [], dropped
    no_vod = _await_vod(ctx, stage)
    if no_vod:
        return "UNKNOWN", [no_vod], None, None, windows, dropped
    host = ctx.measure_host(stage)
    _set(stage, f"measuring on {host.host}", measure_host=host.host)
    try:
        return _measure_on_host(ctx, stage, host, windows, dropped)
    except ylh.HostError as e:
        return "UNKNOWN", [str(e)], None, None, windows, dropped


def _keep_evidence(ctx, stage):
    """Issue 1534: a red verdict keeps the VOD + the restreamer-input capture on the host for the
    pts reading; never raises."""
    host = ctx.measure_host(stage)
    try:
        kept = host.keep_evidence()
        _set(stage, f"evidence kept on {host.host} (~/{ylh.EVIDENCE_BASE}/{host.key}): "
                    + (", ".join(kept) or "nothing to keep"))
    except ylh.HostError as e:
        _set(stage, f"the evidence on {host.host} could NOT be kept: {e}")


def _cleanup_host(ctx, stage):
    """Stop a running prefetch and delete the measurement host's stage dir; never raises."""
    _end_prefetch(stage, "the measurement is over")
    host = ctx.measure_host(stage)
    try:
        host.cleanup()
        _set(stage, f"the stage dir on {host.host} is deleted (the videos with it)")
        return True
    except ylh.HostError as e:
        _set(stage, f"the stage dir on {host.host} could NOT be deleted: {e}")
        return False


def point_bound(inpoint_timeout, budget_s, elapsed_s):
    """The point's bound: its own timeout, cut to what is left of the whole measure step's budget (the
    blocking verdict is already folded, but the job timeout still ends the run); None = no time left."""
    bound = min(inpoint_timeout, budget_s - elapsed_s - POINT_SLACK_S)
    return bound if bound >= POINT_MIN_S else None


def _measure_input_point(ctx, stage, windows, t_start):
    """Issue 1387, REPORT-ONLY: the restreamer-input capture judged on the measurement host with the
    same tool and windows as the VOD, AFTER the blocking verdict is folded, bounded by what is left of
    the measure budget. Never raises; the capture on the stream box is deleted once the host has it."""
    a, st = ctx.a, stage.read()
    tap = st.get("tap")
    why = ylp.input_skip_reason(tap, bool(st.get("tool_ran") and windows))
    bound = point_bound(a.inpoint_timeout, a.measure_budget, time.monotonic() - t_start)
    if not why and bound is None:
        why = (f"under {POINT_MIN_S} s left of the {a.measure_budget:.0f} s measure budget after the YouTube "
               "verdict: the point was not started")
    if why:
        return ylp.not_measured(why)
    try:
        host = ctx.measure_host(stage)
        host.check()
        left = a.measure_budget - (time.monotonic() - t_start) - POINT_SLACK_S - POINT_MIN_S
        if st.get("handed_over") and not st.get("capture_on_host"):
            return ylp.not_measured("the capture did not reach the measurement host before the rig was handed back")
        if not st.get("handed_over"):
            host.pull(a.user, os.environ.get("AV_GATE_SSH_PASSWORD", ""), a.host, tap["path"], ylp.CAPTURE_NAME,
                      timeout=max(30.0, min(ylh.PULL_TIMEOUT_S, left)))  # the pull spends the point's budget too
            _tap_purge(ctx, stage)  # the host has it now
        bound = point_bound(a.inpoint_timeout, a.measure_budget, time.monotonic() - t_start)
        if bound is None:
            return ylp.not_measured(f"the capture's pull used the {a.measure_budget:.0f} s measure budget: "
                                    "the point was not started")
        args = _verdict_args(a, st, windows, host, host.path(recording_name(a.stream_path)),
                             vod=host.path(ylp.CAPTURE_NAME), out=ylp.SUB)
        t0 = time.monotonic()
        rc, out = host.run_point(ylp.SUB, args, bound)
        print(out[-2000:], flush=True)
        stopped = stopped_reason("the restreamer-input verdict", rc, time.monotonic() - t0, bound)
        host.fetch(os.path.join(a.dir, ylp.SUB), sub=ylp.SUB)
        if stopped:
            return ylp.not_measured(stopped)
        with open(os.path.join(a.dir, ylp.SUB, "youtube-leg-verdict.json")) as f:
            return ylp.point_digest(json.load(f), rc)
    except Exception as e:  # noqa: BLE001 -- a report-only point never fails or crashes the stage
        return ylp.not_measured(f"the restreamer-input point failed: {type(e).__name__}: {e}")
    finally:
        _set(stage, "the restreamer-input point is judged (report-only)")


def read_decode_reads(verdict_dir):
    """The decodes' read counters (`<tick map>.reads.json`) by tick map name."""
    out = {}
    try:
        names = sorted(os.listdir(verdict_dir))
    except OSError:
        return out
    for n in names:
        if n.endswith(".reads.json"):
            with contextlib.suppress(OSError, ValueError):
                with open(os.path.join(verdict_dir, n)) as f:
                    out[n[:-len(".reads.json")]] = json.load(f)
    return out


def _write_and_fold(ctx, stage, block):
    path = os.path.join(stage.dir, "youtube-leg-block.json")
    with open(path + ".tmp", "w") as f:  # written twice per run: never a truncated file for the per-point page
        json.dump(block, f, indent=1)
    os.replace(path + ".tmp", path)
    try:
        return fold(ctx.a.verdict_json, block)
    except (OSError, ValueError) as e:
        print(f"    [youtube-leg] could not fold the block into {ctx.a.verdict_json}: {e}", flush=True)
        return False


def do_measure(ctx, stage):
    t_start = stage.read().get("handover_t0") or time.monotonic()
    try:
        verdict, reasons, result, tool_exit, windows, dropped = _measure(ctx, stage)
    except Exception as e:  # noqa: BLE001 -- any crash is a red UNKNOWN block, never a missing one
        traceback.print_exc()
        verdict, reasons, result, tool_exit, windows, dropped = (
            "UNKNOWN", [f"the YouTube stage's measurement crashed: {type(e).__name__}: {e}"], None, None, [], [])
    if dropped:
        reasons = reasons + [f"windows shorter than {WINDOW_MIN_S:.0f} s after the trim, not measured: "
                             + ", ".join(dropped)]
    block = make_block(verdict, reasons, stage.read(), result, tool_exit, windows, dropped)
    block["decode_reads"] = read_decode_reads(os.path.join(stage.dir, "verdict"))
    block["points"] = ylp.points(ylp.not_measured(ylp.PENDING), stage.read().get("tap"))
    folded = _write_and_fold(ctx, stage, block)  # the blocking verdict is on disk before the point starts
    print(f"    [youtube-leg] YouTube end point: {verdict}" + ("" if folded else " (no verdict JSON to fold into)"))
    for r in reasons:
        print(f"      - {r}")
    try:  # issue 1387, REPORT-ONLY: nothing here can change the verdict or the exit
        block["points"] = ylp.points(_measure_input_point(ctx, stage, windows, t_start), stage.read().get("tap"))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if stage.read().get("measure_host"):  # the host was used: its stage dir goes, the videos with it
        if verdict != "PASS":
            _keep_evidence(ctx, stage)
        _cleanup_host(ctx, stage)
    block["events"] = stage.read().get("events", [])  # with the point's and the cleanup's own lines
    _write_and_fold(ctx, stage, block)
    return 0 if verdict == "PASS" else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="issue 1404: the full-path E2E's YouTube stage")
    ap.add_argument("--dir", required=True, help="the stage's state dir")
    ap.add_argument("--host", default="", help="the stream box")
    ap.add_argument("--user", default="newlevel")
    ap.add_argument("--marker", default="", help=f"the dev1 live marker (default $YOUTUBE_LEG_MARKER, {DEFAULT_MARKER})")
    ap.add_argument("--measure-host", default=os.environ.get("YOUTUBE_LEG_MEASURE_HOST", ylh.DEFAULT_HOST),
                    help="where the recording + VOD are pulled, decoded and judged: local, or user@host (ssh)")
    ap.add_argument("--measure-workers", type=int,
                    default=int(os.environ.get("YOUTUBE_LEG_MEASURE_WORKERS", ylh.DEFAULT_WORKERS)))
    ap.add_argument("--stream-platform", choices=("linux", "windows"),
                    default=os.environ.get("YOUTUBE_LEG_STREAM_PLATFORM", "linux"),
                    help="the stream box's class (scripts/lib/stream-box.sh): the host pulls from a Linux box only")
    # 2400 s: dev2 is shared. At load 21-25 the A/V pool sizes 2, not 3, and E2E 41338338452 reached window 8 of 10 at
    # 1500 s. The job timeout (115 min since the issue-1551 pre-roll) holds it: that run took 54 min.
    tool_timeout = float(os.environ.get("YOUTUBE_LEG_TOOL_TIMEOUT_S", 2400))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("start")
    p.add_argument("--requester", default="camera-box full-path E2E")
    p.add_argument("--title", default="camera-box E2E")
    p.add_argument("--ready-deadline", type=float, default=float(os.environ.get("YOUTUBE_LEG_READY_DEADLINE_S", 420)))
    p.add_argument("--busy-poll", type=float, default=15.0)
    p.add_argument("--tap-inpoint", action="store_true",
                   help="issue 1387: also record restreamer's input on the stream box (a report-only point)")
    p = sub.add_parser("stop")
    p.add_argument("--why", default="the E2E stopped recording")
    p.add_argument("--stream-only", action="store_true", help="only the StopStream half (cleanup()'s quick first step)")
    p.add_argument("--record-stopped", action="store_true", help="the stream StopRecord just returned: note the time")
    p = sub.add_parser("recover")
    p.add_argument("--with-session", action="store_true", help="also stop the leftover restreamer session (needs ssh)")
    p = sub.add_parser("watch")
    p.add_argument("--parent", type=int, required=True)
    p.add_argument("--poll", type=float, default=float(os.environ.get("YOUTUBE_LEG_WATCH_POLL_S", 10)))
    p.add_argument("--max-s", type=float, default=4 * 3600.0)
    p.add_argument("--faults", default="", help="issue 1624: INGEST:SECONDS after the recording start, comma separated")
    p = sub.add_parser("prefetch")
    p.add_argument("--stream-path", required=True, help="the stream recording on the stream box (StopRecord)")
    p.add_argument("--decode-timeout", type=float, default=tool_timeout)
    p = sub.add_parser("handover", help="issue 1580: bring all the measurement needs off the rig; rc 0 = done")
    p.add_argument("--stream-path", default="", help="the stream recording on the stream box (StopRecord)")
    p.add_argument("--decode-timeout", type=float, default=tool_timeout)
    p.add_argument("--done-deadline", type=float, default=300.0,
                   help="the VOD is processed during the merge; a late one keeps the rig, and the gate waits its own time")
    sub.add_parser("purge")
    sub.add_parser("purge-tap", help="issue 1387: delete the restreamer-input capture on the stream box")
    p = sub.add_parser("measure")
    p.add_argument("--verdict-json", default="")
    p.add_argument("--stream-path", default="", help="the stream recording on the stream box (StopRecord)")
    p.add_argument("--markers", default="")
    p.add_argument("--schedule", default="")
    p.add_argument("--probe-bin", default="recording-verdict")
    p.add_argument("--done-deadline", type=float, default=float(os.environ.get("YOUTUBE_LEG_DONE_DEADLINE_S", 900)))
    p.add_argument("--tool-timeout", type=float, default=tool_timeout)
    p.add_argument("--decode-timeout", type=float, default=tool_timeout)
    p.add_argument("--inpoint-timeout", type=float, default=float(os.environ.get("YOUTUBE_LEG_INPOINT_TIMEOUT_S", 1500)),
                   help="issue 1387: the bound of the restreamer-input point's verdict run (report-only)")
    p.add_argument("--measure-budget", type=float, default=float(os.environ.get("YOUTUBE_LEG_MEASURE_BUDGET_S", 3600)),
                   help="issue 1387: the whole measure step (VOD wait, verdict, the report-only point) stays "
                        "inside this; the point gets only what the verdict left of it")
    a = ap.parse_args(argv)
    install_cleanup()
    ctx = Ctx(a)
    if a.cmd == "recover":  # needs no stage dir: the marker names everything
        do_recover(ctx, a.with_session)
        return 0
    stage = Stage(a.dir)
    if a.cmd == "start":
        return do_start(ctx, stage)
    if a.cmd == "stop":
        return 0 if do_stop(ctx, stage, a.why, a.stream_only, a.record_stopped) else 1
    if a.cmd == "watch":
        return do_watch(ctx, stage)
    if a.cmd == "prefetch":
        return do_prefetch(ctx, stage)
    if a.cmd == "handover":
        return do_handover(ctx, stage)
    if a.cmd == "purge":
        if stage.read().get("measure_host"):
            _cleanup_host(ctx, stage)
        return 0
    if a.cmd == "purge-tap":  # cleanup(): a restreamer-input capture the gate never measured
        _tap_purge(ctx, stage)
        return 0
    return do_measure(ctx, stage)


if __name__ == "__main__":
    sys.exit(main())
