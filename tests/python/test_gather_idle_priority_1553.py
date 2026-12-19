"""issue 1553 (19.12.2026, release E2E 50442962665 attempt 3): the `[0/8]` bundle-byte gather on a
Linux OBS box must read at IDLE CPU and IO priority.

The gather hashes the six OBS bundle files on strih-snv / stream-snv over ssh while OBS runs. In the
attempt-3 run, strih 'JXS cam5 src' gained an underrun (one repeated frame) in the 5 s audit window
that held this gather (ssh login 06:51:53, "bundle bytes gathered" 06:51:54, audit 06:51:56.5 CET),
and the whole-session video gate failed on it. A measurement must never cost the program a frame
(owner, 1.11. + 30.11.2026), so the gather runs like the strih log read already does
(`nice -n 19 ionice -c 3`, scripts/lib/strih-log-read.sh).

The test runs the REAL remote snippet on a fake box root with a fake `sha256sum` that records the
CPU nice value and IO class it was started with; `nice` and `ionice` are the real tools.
"""
import os
import pathlib
import subprocess

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "manifest-autosource.sh"

FAKE_SHA256SUM = """#!/bin/bash
set -euo pipefail
printf 'nice=%s io=%s\\n' "$(awk '{print $19}' /proc/$$/stat)" "$(ionice -p $$)" >> "$GATHER_PRIO_LOG"
printf '%s  %s\\n' "$(printf 'c%.0s' $(seq 64))" "$1"
"""


def _lib(body, *args):
    script = 'set -euo pipefail\n. "%s"\n%s\n' % (LIB, body)
    r = subprocess.run(["bash", "-c", script, "lib", *args], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _run_gather(tmp_path, builder):
    # The test itself must not already run at nice 19, or a gather without `nice` would read 19 too.
    assert os.nice(0) < 19, "run this test at a normal nice value: at 19 it cannot see a missing nice"
    root = tmp_path / "box-root"
    paths = _lib("linux_obs_box_byte_paths").split() if builder == "linux" else [
        "lib/x86_64-linux-gnu/libobs.so.30",
        "lib/x86_64-linux-gnu/obs-plugins/distroav.so",
        "lib/x86_64-linux-gnu/libobs-opengl.so.30",
    ]
    for p in paths:
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(p.encode())
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "sha256sum").write_text(FAKE_SHA256SUM)
    (fake / "sha256sum").chmod(0o755)
    log = tmp_path / "prio.log"
    snippet = _lib('%s_so_gather_cmd "$1"' % ("linux_obs_box" if builder == "linux" else "imag"), str(root))
    if builder == "imag":
        snippet = snippet.replace('"/usr/$_p"', '"%s/$_p"' % root)
    env = dict(os.environ, PATH="%s:%s" % (fake, os.environ["PATH"]), GATHER_PRIO_LOG=str(log))
    r = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True, timeout=30, env=env)
    assert r.returncode == 0, r.stderr
    return paths, r.stdout, log.read_text().splitlines() if log.exists() else []


def test_the_linux_box_gather_hashes_each_file_at_idle_cpu_and_io_priority(tmp_path):
    paths, out, prio = _run_gather(tmp_path, "linux")
    assert len(out.splitlines()) == len(paths), out
    assert prio == ["nice=19 io=idle"] * len(paths), prio


def test_the_imag_gather_hashes_each_file_at_idle_cpu_and_io_priority(tmp_path):
    paths, out, prio = _run_gather(tmp_path, "imag")
    assert len(out.splitlines()) == len(paths), out
    assert prio == ["nice=19 io=idle"] * len(paths), prio
