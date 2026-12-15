#!/usr/bin/env python3
"""Issue 1404 -- bounded subprocesses for the YouTube-leg tool (ffmpeg, ffprobe, yt-dlp, the probe).

Every child runs in its own process group, so a timeout kills the whole group (an ffmpeg the probe
or yt-dlp started included, never only the direct child), and `install_cleanup()` (called by the
CLI) kills every still-running group when the tool itself is stopped (SIGTERM / SIGINT: a cancelled
CI job must not leave a recording-verdict or a download running on dev1). A failed child's error
carries the tail of its stderr, so a reason like "video is processing" reaches the verdict.
"""
import os
import signal
import subprocess
import sys

_ACTIVE = set()  # process-group ids of the children still running
_STOPPING = False  # set by the signal handler: no new child starts (a pool thread may still try)


def _kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return False
    return True


def run_bounded(cmd, timeout, text=False, check=False, input=None):
    """subprocess.run with a whole-process-group timeout; check=True raises RuntimeError naming the
    command, its exit code and the last 500 characters of its stderr. `input` is written to the
    child's stdin (then closed); without it the child inherits stdin as before."""
    cmd = [str(c) for c in cmd]
    if _STOPPING:
        raise RuntimeError(f"{os.path.basename(cmd[0])} not started: the tool is stopping")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text, start_new_session=True,
                         stdin=subprocess.PIPE if input is not None else None)
    _ACTIVE.add(p.pid)
    if _STOPPING:  # the handler ran between the check and the start: this child goes too
        _kill_group(p.pid)
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(p.pid)
        p.communicate()
        raise
    finally:
        _ACTIVE.discard(p.pid)
    if check and p.returncode != 0:
        tail = (err if text else (err or b"").decode("utf-8", "replace"))[-500:].strip()
        raise RuntimeError(f"{os.path.basename(cmd[0])} exited {p.returncode}: {tail}")
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _on_signal(signum, _frame):
    """The FIRST stop signal kills every child group and exits; a repeat while stopping is ignored.

    The remote step runs under GNU timeout, which relays a TERM it gets to its child AND to its whole
    group, and the stage cleanup TERMs that group too, so the tool can get the signal two or three
    times. Signals merge only while pending: a repeat that arrives once this handler has started would
    run it again in the middle of the first exit (main CI 49455685869, issue 1404). The first pass
    already killed every group and its SystemExit is unwinding, so the repeat returns at once."""
    global _STOPPING
    if _STOPPING:
        return
    _STOPPING = True
    for pgid in list(_ACTIVE):
        _kill_group(pgid)
    print(f"youtube_leg: stopped by signal {signum}, child process groups killed", file=sys.stderr)
    raise SystemExit(128 + signum)


def install_cleanup():
    """Kill every running child group when this process gets SIGTERM / SIGINT."""
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
